"""Workspace administration (audit, members) and product-owner platform administration.

Platform endpoints are separate from customer administration and require
``is_platform_admin``; customer owners cannot reach them.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select

from app.core.permissions import BUILTIN_ROLES, PERMISSIONS
from app.models import AuditEvent, Membership, Plan, Subscription, Tenant, TenantStatus, User

from .deps import AuthContext, WorkspaceContext, platform_admin, workspace_context

router = APIRouter(tags=["administration"])
platform = APIRouter(prefix="/platform", tags=["platform (product owner)"])


@router.get("/audit")
def audit_log(
    limit: int = Query(100, ge=1, le=1000),
    entity: str | None = None,
    record_id: uuid.UUID | None = None,
    ctx: WorkspaceContext = Depends(workspace_context),
):
    ctx.require("audit.read")
    stmt = select(AuditEvent).where(AuditEvent.workspace_id == ctx.workspace_id)
    if entity:
        stmt = stmt.where(AuditEvent.entity == entity)
    if record_id:
        stmt = stmt.where(AuditEvent.record_id == record_id)
    rows = ctx.db.scalars(stmt.order_by(AuditEvent.created_at.desc()).limit(limit))
    return [
        {
            "id": str(a.id),
            "action": a.action,
            "entity": a.entity,
            "record_id": str(a.record_id) if a.record_id else None,
            "actor_id": str(a.actor_id) if a.actor_id else None,
            "details": a.details,
            "ip_address": a.ip_address,
            "created_at": a.created_at.isoformat(),
        }
        for a in rows
    ]


@router.get("/roles")
def roles():
    return {
        "permissions": PERMISSIONS,
        "roles": {k: {**v, "permissions": sorted(v["permissions"])} for k, v in BUILTIN_ROLES.items()},
    }


class MemberIn(BaseModel):
    email: EmailStr
    role: str
    school_ids: list[uuid.UUID] | None = None


@router.get("/members")
def members(ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("member.manage")
    rows = ctx.db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.workspace_id == ctx.workspace_id)
    ).all()
    return [
        {
            "membership_id": str(m.id),
            "user_id": str(u.id),
            "email": u.email,
            "full_name": u.full_name,
            "role": m.role,
            "school_ids": m.school_ids,
            "active": m.active,
        }
        for m, u in rows
    ]


@router.post("/members", status_code=201)
def add_member(body: MemberIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Grant an existing user access. (Email invitations: roadmap phase 2.)"""
    ctx.require("member.manage")
    if body.role not in BUILTIN_ROLES:
        raise HTTPException(422, "Unknown role")
    if body.role == "owner" and ctx.membership.role != "owner":
        raise HTTPException(403, "Only an owner can add owners")
    ctx.db.info["bypass_tenant"] = True  # users are global; lookup only
    try:
        user = ctx.db.scalars(select(User).where(User.email == body.email.lower())).first()
    finally:
        ctx.db.info["bypass_tenant"] = False
    if user is None:
        raise HTTPException(404, "User must register first")
    existing = ctx.db.scalars(
        select(Membership).where(Membership.workspace_id == ctx.workspace_id, Membership.user_id == user.id)
    ).first()
    if existing:
        raise HTTPException(409, "Already a member")
    m = Membership(
        tenant_id=ctx.tenant_id,
        workspace_id=ctx.workspace_id,
        user_id=user.id,
        role=body.role,
        school_ids=[str(s) for s in body.school_ids] if body.school_ids is not None else None,
    )
    ctx.db.add(m)
    ctx.records.audit("member.add", "membership", None, {"user_id": str(user.id), "role": body.role})
    ctx.commit()
    return {"membership_id": str(m.id)}


# ----------------------------------------------------------- platform -------
class PlanIn(BaseModel):
    key: str = Field(pattern="^[a-z0-9_]{2,50}$")
    name_en: str
    name_gu: str | None = None
    price_monthly_inr: Decimal = Field(Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    price_yearly_inr: Decimal = Field(Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    limits: dict = Field(default_factory=dict)
    features: list[str] = Field(default_factory=list)
    active: bool = True


@platform.get("/plans")
def list_plans(auth: AuthContext = Depends(platform_admin)):
    return [
        {
            "key": p.key,
            "name_en": p.name_en,
            "name_gu": p.name_gu,
            "price_monthly_inr": str(p.price_monthly_inr),
            "price_yearly_inr": str(p.price_yearly_inr),
            "limits": p.limits,
            "features": p.features,
            "active": p.active,
        }
        for p in auth.db.scalars(select(Plan).order_by(Plan.price_yearly_inr))
    ]


@platform.put("/plans/{key}")
def upsert_plan(key: str, body: PlanIn, auth: AuthContext = Depends(platform_admin)):
    if key != body.key:
        raise HTTPException(422, "Key mismatch")
    plan = auth.db.scalars(select(Plan).where(Plan.key == key)).first() or Plan(key=key)
    for k, v in body.model_dump().items():
        setattr(plan, k, v)
    auth.db.add(plan)
    auth.db.commit()
    return {"key": key}


@platform.get("/tenants")
def list_tenants(auth: AuthContext = Depends(platform_admin)):
    subs = {s.tenant_id: s for s in auth.db.scalars(select(Subscription))}
    return [
        {
            "id": str(t.id),
            "name": t.name,
            "account_type": t.account_type.value,
            "status": t.status.value,
            "plan": subs[t.id].plan_key if t.id in subs else None,
            "subscription_status": subs[t.id].status.value if t.id in subs else None,
            "created_at": t.created_at.isoformat(),
        }
        for t in auth.db.scalars(select(Tenant))
    ]


class TenantStatusIn(BaseModel):
    status: TenantStatus
    reason: str = Field(min_length=3)


@platform.post("/tenants/{tenant_id}/status")
def set_tenant_status(tenant_id: uuid.UUID, body: TenantStatusIn, auth: AuthContext = Depends(platform_admin)):
    t = auth.db.get(Tenant, tenant_id)
    if t is None:
        raise HTTPException(404, "Tenant not found")
    t.status = body.status
    auth.db.add(
        AuditEvent(
            tenant_id=t.id,
            actor_id=auth.user.id,
            action="platform.tenant_status",
            details={"status": body.status.value, "reason": body.reason},
        )
    )
    auth.db.commit()
    return {"id": str(t.id), "status": t.status.value}
