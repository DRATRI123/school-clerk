"""Tenants, workspaces, users, memberships, sessions, plans, subscriptions."""

from __future__ import annotations

import datetime as dt
import enum
import uuid
from decimal import Decimal

from sqlalchemy import Boolean, Enum, ForeignKey, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TenantScoped, utcnow


class AccountType(str, enum.Enum):
    individual = "individual"
    school = "school"
    organization = "organization"
    professional = "professional"


class TenantStatus(str, enum.Enum):
    active = "active"
    suspended = "suspended"
    pending_deletion = "pending_deletion"


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200))
    account_type: Mapped[AccountType] = mapped_column(Enum(AccountType, native_enum=False, length=20))
    status: Mapped[TenantStatus] = mapped_column(
        Enum(TenantStatus, native_enum=False, length=20), default=TenantStatus.active
    )
    state_code: Mapped[str] = mapped_column(String(8), default="GJ")  # for multi-state rule packs
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class Workspace(TenantScoped, Base):
    """Isolated data space. A professional account has one per client school."""

    __tablename__ = "workspaces"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(200))
    preferred_language: Mapped[str] = mapped_column(String(5), default="gu")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    mfa_secret: Mapped[str | None] = mapped_column(String(255))  # encrypted
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[dt.datetime | None]
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class Membership(TenantScoped, Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("workspace_id", "user_id", name="uq_membership_workspace_user"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(50))
    # None = all schools in the workspace; else list of school UUID strings
    school_ids: Mapped[list | None]
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class CustomRole(TenantScoped, Base):
    __tablename__ = "custom_roles"
    __table_args__ = (UniqueConstraint("tenant_id", "key", name="uq_custom_role_key"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(50))
    name_en: Mapped[str] = mapped_column(String(100))
    name_gu: Mapped[str | None] = mapped_column(String(100))
    permissions: Mapped[list] = mapped_column(default=list)


class UserSession(Base):
    """Refresh-token session per device, for device/session management."""

    __tablename__ = "user_sessions"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    refresh_token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    device_name: Mapped[str | None] = mapped_column(String(200))
    ip_address: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    last_used_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[dt.datetime]
    revoked_at: Mapped[dt.datetime | None]


class Plan(Base):
    """Product-owner managed plan catalogue (pricing is data, not code)."""

    __tablename__ = "plans"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(50), unique=True)
    name_en: Mapped[str] = mapped_column(String(100))
    name_gu: Mapped[str | None] = mapped_column(String(100))
    price_monthly_inr: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    price_yearly_inr: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    limits: Mapped[dict] = mapped_column(default=dict)  # {"employees": 50, "users": 3, ...}; -1 = unlimited
    features: Mapped[list] = mapped_column(default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class SubscriptionStatus(str, enum.Enum):
    trial = "trial"
    active = "active"
    past_due = "past_due"
    suspended = "suspended"
    cancelled = "cancelled"


class Subscription(TenantScoped, Base):
    __tablename__ = "subscriptions"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    plan_key: Mapped[str] = mapped_column(String(50))
    status: Mapped[SubscriptionStatus] = mapped_column(Enum(SubscriptionStatus, native_enum=False, length=20))
    billing_cycle: Mapped[str] = mapped_column(String(10), default="yearly")
    current_period_end: Mapped[dt.datetime]
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    # Billing (Part 20): the paid period and its price drive pro-rata credit on a plan change.
    period_start: Mapped[dt.datetime | None]
    period_amount_inr: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    credit_inr: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"))
    suspended_reason: Mapped[str | None] = mapped_column(String(500))
