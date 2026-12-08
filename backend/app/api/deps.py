"""Request context: authentication, workspace membership, permissions, tenant-scoped session."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import jwt
from fastapi import Depends, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.billing.service import enforce_subscription
from app.core.config import Settings
from app.core.db import utcnow
from app.core.permissions import role_permissions
from app.core.security import decode_access_token
from app.models import CustomRole, Membership, Tenant, TenantStatus, User, UserSession
from app.sync.service import Actor, RecordService

bearer = HTTPBearer(auto_error=False)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def raw_session(request: Request) -> Iterator[Session]:
    """Unscoped session for auth/platform endpoints only."""
    s = request.app.state.sessionmaker()
    s.info.update(bypass_tenant=True)
    try:
        yield s
    finally:
        s.rollback()
        s.close()


@dataclass
class AuthContext:
    user: User
    session_id: uuid.UUID
    db: Session


def current_user(
    request: Request, creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(raw_session)
) -> AuthContext:
    if creds is None:
        raise HTTPException(401, "Not authenticated")
    try:
        payload = decode_access_token(request.app.state.settings.secret_key, creds.credentials)
    except jwt.PyJWTError as exc:
        raise HTTPException(401, "Invalid or expired token") from exc
    user = db.get(User, uuid.UUID(payload["sub"]))
    sess = db.get(UserSession, uuid.UUID(payload["sid"]))
    if user is None or not user.is_active or sess is None or sess.revoked_at is not None:
        raise HTTPException(401, "Session ended")
    return AuthContext(user=user, session_id=sess.id, db=db)


@dataclass
class WorkspaceContext:
    user: User
    membership: Membership
    tenant_id: uuid.UUID
    workspace_id: uuid.UUID
    db: Session
    actor: Actor
    settings: Settings

    @property
    def records(self) -> RecordService:
        return RecordService(self.db, self.actor, self.settings.deployment_mode)

    def require(self, perm: str) -> None:
        if not self.actor.can(perm):
            raise HTTPException(403, f"Permission required: {perm}")

    def commit(self) -> None:
        self.db.commit()


def workspace_context(
    request: Request,
    auth: AuthContext = Depends(current_user),
    x_workspace_id: str | None = Header(None),
    x_device_id: str | None = Header(None),
) -> WorkspaceContext:
    db = auth.db
    if not x_workspace_id:
        raise HTTPException(400, "X-Workspace-Id header required")
    try:
        wid = uuid.UUID(x_workspace_id)
    except ValueError as exc:
        raise HTTPException(400, "Invalid X-Workspace-Id") from exc
    m = db.scalars(
        select(Membership).where(
            Membership.user_id == auth.user.id, Membership.workspace_id == wid, Membership.active.is_(True)
        )
    ).first()
    if m is None:
        raise HTTPException(403, "No access to this workspace")
    tenant = db.get(Tenant, m.tenant_id)
    if tenant is None or tenant.status != TenantStatus.active:
        raise HTTPException(403, "Account is suspended")
    custom = {r.key: r.permissions for r in db.scalars(select(CustomRole).where(CustomRole.tenant_id == m.tenant_id))}
    perms = role_permissions(m.role, custom)
    # Switch the session from bypass to strict tenant/workspace scope.
    db.info.update(bypass_tenant=False, tenant_id=m.tenant_id, workspace_id=wid)
    # Expired / suspended subscription: reads stay open, most writes answer 402 (app/billing).
    if request.app.state.settings.billing_enforced:
        enforce_subscription(
            db, m.tenant_id, request.method, request.url.path, request.app.state.settings.deployment_mode
        )
    sess = db.get(UserSession, auth.session_id)
    sess.last_used_at = utcnow()
    actor = Actor(
        user_id=auth.user.id,
        permissions=perms,
        school_ids=m.school_ids,
        device_id=(x_device_id or None) and x_device_id[:100],
        ip=request.client.host if request.client else None,
        role=m.role,
    )
    return WorkspaceContext(auth.user, m, m.tenant_id, wid, db, actor, request.app.state.settings)


def platform_admin(auth: AuthContext = Depends(current_user)) -> AuthContext:
    if not auth.user.is_platform_admin:
        raise HTTPException(403, "Platform administrators only")
    return auth
