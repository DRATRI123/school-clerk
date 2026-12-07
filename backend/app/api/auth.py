from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import crypto
from app.core.db import utcnow
from app.core.permissions import BUILTIN_ROLES, role_permissions
from app.core.security import (
    create_access_token,
    hash_password,
    hash_token,
    new_refresh_token,
    new_totp_secret,
    password_problems,
    totp_uri,
    verify_password,
    verify_totp,
)
from app.models import (
    AccountType,
    AuditEvent,
    Membership,
    Subscription,
    SubscriptionStatus,
    Tenant,
    User,
    UserSession,
    Workspace,
)

from .deps import AuthContext, current_user, get_settings, raw_session

router = APIRouter(prefix="/auth", tags=["auth"])

LOCKOUT_THRESHOLD = 8
LOCKOUT_MINUTES = 15


class RegisterIn(BaseModel):
    email: EmailStr
    password: str
    full_name: str = Field(min_length=1, max_length=200)
    account_type: AccountType = AccountType.individual
    organization_name: str | None = None
    workspace_name: str | None = None
    preferred_language: str = Field("gu", pattern="^(gu|en)$")


class LoginIn(BaseModel):
    email: EmailStr
    password: str
    mfa_code: str | None = None
    device_name: str | None = Field(None, max_length=200)


class RefreshIn(BaseModel):
    refresh_token: str


def _issue(db: Session, request: Request, user: User, device_name: str | None) -> dict:
    settings = request.app.state.settings
    token, token_hash = new_refresh_token()
    sess = UserSession(
        user_id=user.id,
        refresh_token_hash=token_hash,
        device_name=device_name,
        ip_address=request.client.host if request.client else None,
        expires_at=utcnow() + dt.timedelta(days=settings.refresh_token_days),
    )
    db.add(sess)
    db.flush()
    return {
        "access_token": create_access_token(settings.secret_key, user.id, sess.id, settings.access_token_minutes),
        "refresh_token": token,
        "token_type": "bearer",
        "expires_in": settings.access_token_minutes * 60,
    }


def _workspaces(db: Session, user: User) -> list[dict]:
    rows = db.execute(
        select(Membership, Workspace, Tenant)
        .join(Workspace, Workspace.id == Membership.workspace_id)
        .join(Tenant, Tenant.id == Membership.tenant_id)
        .where(Membership.user_id == user.id, Membership.active.is_(True))
    ).all()
    return [
        {
            "workspace_id": str(w.id),
            "workspace_name": w.name,
            "tenant_id": str(t.id),
            "tenant_name": t.name,
            "account_type": t.account_type.value,
            "role": m.role,
            "role_name_gu": BUILTIN_ROLES.get(m.role, {}).get("name_gu"),
            "permissions": sorted(role_permissions(m.role)),
        }
        for m, w, t in rows
    ]


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, db: Session = Depends(raw_session)):
    problems = password_problems(body.password)
    if problems:
        raise HTTPException(422, "Password needs " + ", ".join(problems))
    email = body.email.lower()
    if db.scalars(select(User).where(User.email == email)).first():
        raise HTTPException(409, "An account with this email already exists")
    settings = get_settings(request)
    user = User(
        email=email,
        password_hash=hash_password(body.password),
        full_name=body.full_name,
        preferred_language=body.preferred_language,
    )
    tenant = Tenant(name=body.organization_name or body.full_name, account_type=body.account_type)
    db.add_all([user, tenant])
    db.flush()
    ws = Workspace(tenant_id=tenant.id, name=body.workspace_name or body.organization_name or body.full_name)
    db.add(ws)
    db.flush()
    db.add(Membership(tenant_id=tenant.id, workspace_id=ws.id, user_id=user.id, role="owner"))
    db.add(
        Subscription(
            tenant_id=tenant.id,
            plan_key="trial",
            status=SubscriptionStatus.trial,
            current_period_end=utcnow() + dt.timedelta(days=settings.trial_days),
        )
    )
    db.add(
        AuditEvent(
            tenant_id=tenant.id,
            workspace_id=ws.id,
            actor_id=user.id,
            action="account.register",
            details={"account_type": body.account_type.value},
        )
    )
    tokens = _issue(db, request, user, "registration")
    db.commit()
    return {
        **tokens,
        "user_id": str(user.id),
        "tenant_id": str(tenant.id),
        "workspace_id": str(ws.id),
        "workspaces": _workspaces(db, user),
    }


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(raw_session)):
    limiter = request.app.state.login_limiter
    ip = request.client.host if request.client else "?"
    if not limiter.hit(f"{ip}:{body.email.lower()}"):
        raise HTTPException(429, "Too many login attempts. Try again in a minute.")
    user = db.scalars(select(User).where(User.email == body.email.lower())).first()
    now = utcnow()
    if user and user.locked_until and _aware(user.locked_until) > now:
        raise HTTPException(423, "Account temporarily locked after failed attempts")
    if user is None or not user.is_active or not verify_password(user.password_hash, body.password):
        if user is not None:
            user.failed_logins += 1
            if user.failed_logins >= LOCKOUT_THRESHOLD:
                user.locked_until = now + dt.timedelta(minutes=LOCKOUT_MINUTES)
                user.failed_logins = 0
            db.commit()
        raise HTTPException(401, "Incorrect email or password")
    if user.mfa_enabled:
        if not body.mfa_code:
            raise HTTPException(401, detail={"code": "mfa_required", "message": "Enter the 6-digit code"})
        if not verify_totp(crypto.decrypt(user.mfa_secret), body.mfa_code):
            raise HTTPException(401, "Invalid MFA code")
    user.failed_logins = 0
    user.locked_until = None
    tokens = _issue(db, request, user, body.device_name)
    db.commit()
    return {**tokens, "user_id": str(user.id), "workspaces": _workspaces(db, user)}


@router.post("/refresh")
def refresh(body: RefreshIn, request: Request, db: Session = Depends(raw_session)):
    sess = db.scalars(
        select(UserSession).where(UserSession.refresh_token_hash == hash_token(body.refresh_token))
    ).first()
    if sess is None or sess.revoked_at is not None or _aware(sess.expires_at) < utcnow():
        raise HTTPException(401, "Session expired; please sign in again")
    user = db.get(User, sess.user_id)
    if user is None or not user.is_active:
        raise HTTPException(401, "Account disabled")
    # rotate: old refresh token becomes invalid
    sess.revoked_at = utcnow()
    tokens = _issue(db, request, user, sess.device_name)
    db.commit()
    return tokens


@router.post("/logout", status_code=204)
def logout(auth: AuthContext = Depends(current_user)):
    sess = auth.db.get(UserSession, auth.session_id)
    sess.revoked_at = utcnow()
    auth.db.commit()


@router.get("/me")
def me(auth: AuthContext = Depends(current_user)):
    u = auth.user
    return {
        "id": str(u.id),
        "email": u.email,
        "full_name": u.full_name,
        "preferred_language": u.preferred_language,
        "mfa_enabled": u.mfa_enabled,
        "is_platform_admin": u.is_platform_admin,
        "workspaces": _workspaces(auth.db, u),
    }


@router.get("/sessions")
def sessions(auth: AuthContext = Depends(current_user)):
    rows = auth.db.scalars(
        select(UserSession)
        .where(UserSession.user_id == auth.user.id, UserSession.revoked_at.is_(None))
        .order_by(UserSession.last_used_at.desc())
    ).all()
    return [
        {
            "id": str(s.id),
            "device_name": s.device_name,
            "ip_address": s.ip_address,
            "created_at": s.created_at.isoformat(),
            "last_used_at": s.last_used_at.isoformat(),
            "current": s.id == auth.session_id,
        }
        for s in rows
    ]


@router.delete("/sessions/{session_id}", status_code=204)
def revoke_session(session_id: uuid.UUID, auth: AuthContext = Depends(current_user)):
    s = auth.db.get(UserSession, session_id)
    if s is None or s.user_id != auth.user.id:
        raise HTTPException(404, "Session not found")
    s.revoked_at = utcnow()
    auth.db.commit()


@router.post("/mfa/setup")
def mfa_setup(request: Request, auth: AuthContext = Depends(current_user)):
    secret = new_totp_secret()
    auth.user.mfa_secret = crypto.encrypt(secret)
    auth.user.mfa_enabled = False
    auth.db.commit()
    return {"secret": secret, "otpauth_uri": totp_uri(secret, auth.user.email, get_settings(request).product_name)}


class MfaEnableIn(BaseModel):
    code: str


@router.post("/mfa/enable")
def mfa_enable(body: MfaEnableIn, auth: AuthContext = Depends(current_user)):
    if not auth.user.mfa_secret or not verify_totp(crypto.decrypt(auth.user.mfa_secret), body.code):
        raise HTTPException(400, "Invalid code")
    auth.user.mfa_enabled = True
    auth.db.commit()
    return {"mfa_enabled": True}


def _aware(d: dt.datetime) -> dt.datetime:
    return d if d.tzinfo else d.replace(tzinfo=dt.UTC)
