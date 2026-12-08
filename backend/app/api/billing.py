"""Subscription & billing (Part 20).

* ``/billing/*`` - customer side (permission ``billing.manage``; ``/billing/status`` is open
  to every member so the app can show the read-only banner).
* ``/platform/billing/*`` - product-owner side (``is_platform_admin``): confirm manual
  payments (maker-checker), credit notes, suspend / reinstate / extend subscriptions,
  run reminders.
* ``/billing/webhooks/razorpay`` - signed gateway webhook (no user session).

A subscription is activated only after the server verified the gateway's signature and
fetched the payment, or a signed webhook arrived, or an admin confirmed a manual
payment; never on the browser's word alone. Activation is idempotent per payment.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import uuid
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.billing import service as bs
from app.billing.invoice_doc import invoice_html, invoice_pdf
from app.billing.providers import ProviderError, get_provider, razorpay_provider
from app.billing.reminders import send_renewal_reminders
from app.core.db import utcnow
from app.models import (
    BillingProfile,
    Employee,
    Invoice,
    Membership,
    Payment,
    Plan,
    School,
    Subscription,
    SubscriptionStatus,
    Tenant,
    WebhookEvent,
    Workspace,
)
from app.sync.service import ServiceError

from .deps import AuthContext, WorkspaceContext, platform_admin, workspace_context

router = APIRouter(prefix="/billing", tags=["billing"])
platform_billing = APIRouter(prefix="/platform/billing", tags=["platform (product owner)"])
webhooks = APIRouter(prefix="/billing/webhooks", tags=["billing"])
log = logging.getLogger("scp.billing")

GSTIN_RE = r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$"
MANUAL_METHODS = Literal["bank_transfer", "cheque", "upi", "cash", "other"]
DEFAULT_MANUAL_INSTRUCTIONS = (
    "Pay by bank transfer, cheque or UPI to the account shown on our quotation and send the "
    "transaction reference (UTR / cheque number) below. Your plan is activated after we confirm it."
)


def _transport(request: Request):
    return getattr(request.app.state, "payment_transport", None)


def _paise(amount) -> int:
    return int(bs.money(amount) * 100)


def _tenant(db: Session, tenant_id) -> Tenant:
    t = db.get(Tenant, tenant_id)
    if t is None:
        raise HTTPException(404, "Tenant not found")
    return t


# ================================================================ customer ==
@router.get("/status")
def status(ctx: WorkspaceContext = Depends(workspace_context)):
    """Lifecycle state for the banner; every member may read it."""
    sub = bs.latest_subscription(ctx.db, ctx.tenant_id)
    return {"plan_key": sub.plan_key if sub else None, **bs.subscription_state(sub)}


def _usage(ctx: WorkspaceContext) -> dict:
    db = ctx.db
    return {
        "employees": db.scalar(select(func.count()).select_from(Employee).where(Employee.deleted_at.is_(None))) or 0,
        "schools": db.scalar(select(func.count()).select_from(School).where(School.deleted_at.is_(None))) or 0,
        "users": db.scalar(select(func.count(func.distinct(Membership.user_id))).where(Membership.active.is_(True)))
        or 0,
        "workspaces": db.scalar(select(func.count()).select_from(Workspace)) or 0,
    }


def _plan_view(p: Plan) -> dict:
    return {
        "key": p.key,
        "name_en": p.name_en,
        "name_gu": p.name_gu,
        "price_monthly_inr": str(bs.money(p.price_monthly_inr)),
        "price_yearly_inr": str(bs.money(p.price_yearly_inr)),
        "limits": p.limits,
        "features": p.features,
    }


@router.get("/summary")
def summary(request: Request, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("billing.manage")
    sub = bs.latest_subscription(ctx.db, ctx.tenant_id)
    plan = ctx.db.scalars(select(Plan).where(Plan.key == sub.plan_key)).first() if sub else None
    provider = get_provider(ctx.settings, _transport(request))
    pack = bs.load_pack()
    return {
        "subscription": {
            "plan_key": sub.plan_key if sub else None,
            "plan_name_en": plan.name_en if plan else None,
            "plan_name_gu": plan.name_gu if plan else None,
            "status": sub.status.value if sub else None,
            "billing_cycle": sub.billing_cycle if sub else None,
            "current_period_end": bs.aware(sub.current_period_end).isoformat() if sub else None,
            "credit_inr": str(bs.money(sub.credit_inr)) if sub else "0.00",
            "suspended_reason": sub.suspended_reason if sub else None,
            **bs.subscription_state(sub),
        },
        "limits": plan.limits if plan else {},
        "usage": _usage(ctx),
        "usage_scope_note": "Employees and schools are counted in this workspace; users and workspaces in the account.",
        "plans": [
            _plan_view(p) for p in ctx.db.scalars(select(Plan).where(Plan.active.is_(True), Plan.key != "trial"))
        ],
        "payment": {
            "provider": provider.name,
            "razorpay_key_id": provider.key_id if provider.name == "razorpay" else None,
            "manual_instructions": ctx.settings.billing_manual_instructions or DEFAULT_MANUAL_INSTRUCTIONS,
        },
        "grace_days": pack["grace_days"],
        "rules": bs.pack_info(pack),
        "notice_en": bs.NOTICE_EN,
        "notice_gu": bs.NOTICE_GU,
    }


@router.get("/quote")
def quote(
    plan_key: str,
    billing_cycle: Literal["monthly", "yearly"] = "yearly",
    ctx: WorkspaceContext = Depends(workspace_context),
):
    ctx.require("billing.manage")
    return bs.make_quote(
        ctx.db, _tenant(ctx.db, ctx.tenant_id), bs.get_plan(ctx.db, plan_key), billing_cycle, ctx.settings
    )


class ProfileIn(BaseModel):
    legal_name: str = Field(min_length=2, max_length=300)
    gstin: str | None = Field(None, pattern=GSTIN_RE)
    state_code: str = Field(pattern=r"^[0-9]{2}$")
    address: str | None = Field(None, max_length=1000)
    email: str | None = Field(None, max_length=254)

    @field_validator("gstin", mode="before")
    @classmethod
    def _upper(cls, v):
        return (v or "").strip().upper() or None


def _profile_view(p: BillingProfile | None) -> dict | None:
    if p is None:
        return None
    return {
        "legal_name": p.legal_name,
        "gstin": p.gstin,
        "state_code": p.state_code,
        "address": p.address,
        "email": p.email,
    }


@router.get("/profile")
def get_profile(ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("billing.manage")
    prof = ctx.db.scalars(select(BillingProfile)).first()
    return {"profile": _profile_view(prof), "state_codes": bs.load_pack()["state_codes"]}


@router.put("/profile")
def put_profile(body: ProfileIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("billing.manage")
    codes = bs.load_pack()["state_codes"]
    if body.state_code not in codes:
        raise ServiceError("Unknown GST state code", code="invalid_value")
    if body.gstin and body.gstin[:2] != body.state_code:
        raise ServiceError("The GSTIN's first two digits must match the state code", code="invalid_value")
    prof = ctx.db.scalars(select(BillingProfile)).first() or BillingProfile(tenant_id=ctx.tenant_id)
    for k, v in body.model_dump().items():
        setattr(prof, k, v)
    prof.updated_by, prof.updated_at = ctx.user.id, utcnow()
    ctx.db.add(prof)
    bs.audit(
        ctx.db,
        ctx.tenant_id,
        "billing.profile",
        actor_id=ctx.user.id,
        workspace_id=ctx.workspace_id,
        details={"fields": sorted(body.model_fields_set)},
    )
    ctx.commit()
    return _profile_view(prof)


class CheckoutIn(BaseModel):
    plan_key: str
    billing_cycle: Literal["monthly", "yearly"] = "yearly"


@router.post("/checkout")
def checkout(body: CheckoutIn, request: Request, ctx: WorkspaceContext = Depends(workspace_context)):
    """Open a gateway order for the server-computed amount. When credit covers the whole
    amount, the change is applied at once with a zero-value invoice."""
    ctx.require("billing.manage")
    tenant = _tenant(ctx.db, ctx.tenant_id)
    q = bs.make_quote(ctx.db, tenant, bs.get_plan(ctx.db, body.plan_key), body.billing_cycle, ctx.settings)
    if Decimal(q["total"]) <= 0:
        p = bs.new_payment(ctx.db, tenant, q, provider="credit", recorded_by=ctx.user.id, method="credit")
        inv = bs.activate_payment(ctx.db, p, actor_id=ctx.user.id, settings=ctx.settings)
        ctx.commit()
        return {"status": "paid", "payment": bs.payment_view(p), "invoice": bs.invoice_view(inv), "quote": q}
    provider = get_provider(ctx.settings, _transport(request))
    if provider.name != "razorpay":
        raise ServiceError(
            "Online payment is not configured. Pay by bank transfer, cheque or UPI and submit the reference.",
            code="gateway_not_configured",
            details={"manual_instructions": ctx.settings.billing_manual_instructions or DEFAULT_MANUAL_INSTRUCTIONS},
        )
    p = bs.new_payment(ctx.db, tenant, q, provider="razorpay", recorded_by=ctx.user.id)
    try:
        order = provider.create_order(
            _paise(q["total"]),
            f"scp-{p.id.hex[:20]}",
            {"tenant_id": str(tenant.id), "payment_id": str(p.id), "plan": q["plan_key"]},
        )
    except ProviderError as exc:
        raise ServiceError(str(exc), code="gateway_error") from exc
    if int(order.get("amount", -1)) != _paise(q["total"]):
        raise ServiceError("Gateway returned a different amount", code="gateway_error")
    p.provider_order_id = order["id"]
    bs.audit(
        ctx.db,
        ctx.tenant_id,
        "billing.checkout",
        actor_id=ctx.user.id,
        record_id=p.id,
        workspace_id=ctx.workspace_id,
        details={"plan": q["plan_key"], "total": q["total"], "order": order["id"]},
    )
    ctx.commit()
    return {
        "status": "created",
        "payment_id": str(p.id),
        "quote": q,
        "razorpay": {
            "key": provider.key_id,
            "order_id": order["id"],
            "amount": order["amount"],
            "currency": "INR",
            "name": ctx.settings.billing_seller_name,
            "description": f"{q['plan_name']} ({q['billing_cycle']})",
        },
    }


class VerifyIn(BaseModel):
    razorpay_order_id: str = Field(min_length=3, max_length=100)
    razorpay_payment_id: str = Field(min_length=3, max_length=100)
    razorpay_signature: str = Field(min_length=10, max_length=200)


@router.post("/razorpay/verify")
def razorpay_verify(body: VerifyIn, request: Request, ctx: WorkspaceContext = Depends(workspace_context)):
    """Checkout handler callback. The signature is checked with the key secret and the
    payment is fetched from Razorpay before anything is activated."""
    ctx.require("billing.manage")
    rp = razorpay_provider(ctx.settings, _transport(request))
    if not rp.enabled:
        raise ServiceError("Online payment is not configured", code="gateway_not_configured")
    p = ctx.db.scalars(
        select(Payment).where(Payment.provider == "razorpay", Payment.provider_order_id == body.razorpay_order_id)
    ).first()
    if p is None:
        raise HTTPException(404, "Order not found")
    if not rp.verify_payment_signature(body.razorpay_order_id, body.razorpay_payment_id, body.razorpay_signature):
        bs.audit(
            ctx.db,
            ctx.tenant_id,
            "billing.signature_invalid",
            actor_id=ctx.user.id,
            record_id=p.id,
            workspace_id=ctx.workspace_id,
        )
        ctx.commit()
        raise ServiceError("Payment signature is not valid", code="invalid_signature")
    if p.status == "paid":
        return {"status": "paid", "payment": bs.payment_view(p), "invoice_id": str(p.invoice_id)}
    try:
        data = rp.fetch_payment(body.razorpay_payment_id)
    except ProviderError as exc:
        raise ServiceError(str(exc), code="gateway_error") from exc
    if data.get("order_id") != p.provider_order_id or int(data.get("amount", -1)) != _paise(p.amount_inr):
        raise ServiceError("Payment does not match the order", code="payment_mismatch")
    p.provider_payment_id = body.razorpay_payment_id
    p.method = data.get("method")
    if data.get("status") == "captured":
        inv = bs.activate_payment(ctx.db, p, actor_id=ctx.user.id, settings=ctx.settings)
        ctx.commit()
        return {"status": "paid", "payment": bs.payment_view(p), "invoice": bs.invoice_view(inv)}
    if data.get("status") == "authorized":
        p.status = "pending"  # activated by the payment.captured webhook
        ctx.commit()
        return {"status": "pending", "payment": bs.payment_view(p)}
    p.status, p.failure_reason = "failed", f"gateway status {data.get('status')}"
    ctx.commit()
    return {"status": "failed", "payment": bs.payment_view(p)}


class ManualIn(BaseModel):
    plan_key: str
    billing_cycle: Literal["monthly", "yearly"] = "yearly"
    method: MANUAL_METHODS
    reference: str = Field(min_length=3, max_length=100)
    paid_on: dt.date
    note: str | None = Field(None, max_length=1000)


def _manual_payment(db: Session, tenant: Tenant, q: dict, body: ManualIn, recorded_by) -> Payment:
    ref = " ".join(body.reference.split()).upper()
    sp = db.begin_nested()
    try:
        p = bs.new_payment(
            db,
            tenant,
            q,
            provider="manual",
            recorded_by=recorded_by,
            status="pending",
            method=body.method,
            reference=ref,
            provider_payment_id=f"{body.method}:{ref}",
            paid_on=body.paid_on,
            note=body.note,
        )
        sp.commit()
    except IntegrityError as exc:
        sp.rollback()
        raise ServiceError("This payment reference was already recorded", code="duplicate_reference") from exc
    bs.audit(
        db,
        tenant.id,
        "billing.manual_record",
        actor_id=recorded_by,
        record_id=p.id,
        details={"method": body.method, "plan": q["plan_key"], "total": q["total"]},
    )
    return p


@router.post("/manual-payments", status_code=201)
def submit_manual(body: ManualIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """The customer reports a bank / cheque / UPI payment; a product-owner admin confirms it."""
    ctx.require("billing.manage")
    tenant = _tenant(ctx.db, ctx.tenant_id)
    q = bs.make_quote(ctx.db, tenant, bs.get_plan(ctx.db, body.plan_key), body.billing_cycle, ctx.settings)
    p = _manual_payment(ctx.db, tenant, q, body, ctx.user.id)
    ctx.commit()
    return bs.payment_view(p)


@router.get("/payments")
def payments(ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("billing.manage")
    return [bs.payment_view(p) for p in ctx.db.scalars(select(Payment).order_by(Payment.created_at.desc()).limit(200))]


@router.get("/invoices")
def invoices(ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("billing.manage")
    rows = ctx.db.scalars(select(Invoice).order_by(Invoice.issue_date.desc(), Invoice.seq.desc()).limit(500))
    return [bs.invoice_view(i) for i in rows]


def _download(db: Session, inv: Invoice, fmt: str) -> Response:
    original = db.get(Invoice, inv.original_invoice_id) if inv.original_invoice_id else None
    view = bs.invoice_view(inv)
    oview = bs.invoice_view(original) if original else None
    name = inv.number.replace("/", "-")
    if fmt == "pdf":
        try:
            content = invoice_pdf(view, oview)
        except Exception:  # noqa: BLE001 - Chromium missing: fall back to printable HTML
            log.warning("invoice PDF unavailable, serving HTML", exc_info=True)
        else:
            return Response(
                content,
                media_type="application/pdf",
                headers={"Content-Disposition": f'attachment; filename="{name}.pdf"'},
            )
    return HTMLResponse(invoice_html(view, oview), headers={"X-Invoice-Format": "html", "Cache-Control": "no-store"})


@router.get("/invoices/{invoice_id}/download")
def download_invoice(
    invoice_id: uuid.UUID,
    format: Literal["pdf", "html"] = "pdf",
    ctx: WorkspaceContext = Depends(workspace_context),
):
    ctx.require("billing.manage")
    inv = ctx.db.get(Invoice, invoice_id)
    if inv is None or inv.tenant_id != ctx.tenant_id:
        raise HTTPException(404, "Invoice not found")
    return _download(ctx.db, inv, format)


# ============================================================== webhooks ====
def _process_webhook(factory, settings, transport, body: bytes, signature: str, event_id: str | None) -> dict:
    rp = razorpay_provider(settings, transport)
    if not rp.webhooks_enabled:
        raise HTTPException(503, "Webhooks are not configured")
    if not rp.verify_webhook(body, signature):
        raise HTTPException(400, "Invalid webhook signature")
    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise HTTPException(400, "Invalid JSON") from exc
    event = str(payload.get("event", ""))[:60]
    event_id = (event_id or hashlib.sha256(body).hexdigest())[:100]
    with factory() as db:
        db.info["bypass_tenant"] = True
        try:
            db.add(WebhookEvent(provider="razorpay", event_id=event_id, event=event))
            db.flush()
        except IntegrityError:
            db.rollback()
            return {"status": "duplicate"}
        result = "ignored"
        entity = ((payload.get("payload") or {}).get("payment") or {}).get("entity") or {}
        order_id, payment_id = entity.get("order_id"), entity.get("id")
        p = (
            db.scalars(
                select(Payment).where(Payment.provider == "razorpay", Payment.provider_order_id == order_id)
            ).first()
            if order_id
            else None
        )
        if event in ("payment.captured", "order.paid"):
            if p is None:
                result = "unknown_order"
            elif int(entity.get("amount", -1)) != _paise(p.amount_inr):
                result = "amount_mismatch"
                bs.audit(db, p.tenant_id, "billing.webhook_mismatch", record_id=p.id, details={"event": event})
            else:
                if p.provider_payment_id is None:
                    p.provider_payment_id = payment_id
                p.method = p.method or entity.get("method")
                was_paid = p.status == "paid"
                bs.activate_payment(db, p, actor_id=None, settings=settings)
                result = "already_paid" if was_paid else "activated"
        elif event == "payment.failed" and p is not None and p.status != "paid":
            p.status = "failed"
            p.failure_reason = str(entity.get("error_description") or "payment failed")[:500]
            result = "failed"
        db.scalars(select(WebhookEvent).where(WebhookEvent.event_id == event_id)).one().result = result
        db.commit()
        return {"status": result}


@webhooks.post("/razorpay")
async def razorpay_webhook(request: Request):
    body = await request.body()
    return await run_in_threadpool(
        _process_webhook,
        request.app.state.sessionmaker,
        request.app.state.settings,
        _transport(request),
        body,
        request.headers.get("x-razorpay-signature", ""),
        request.headers.get("x-razorpay-event-id"),
    )


# ============================================================== platform ====
@platform_billing.get("/payments")
def platform_payments(
    status: str | None = None, tenant_id: uuid.UUID | None = None, auth: AuthContext = Depends(platform_admin)
):
    stmt = select(Payment)
    if status:
        stmt = stmt.where(Payment.status == status)
    if tenant_id:
        stmt = stmt.where(Payment.tenant_id == tenant_id)
    return [bs.payment_view(p) for p in auth.db.scalars(stmt.order_by(Payment.created_at.desc()).limit(500))]


class PlatformManualIn(ManualIn):
    tenant_id: uuid.UUID
    amount_inr: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


@platform_billing.post("/manual-payments", status_code=201)
def platform_record_manual(body: PlatformManualIn, request: Request, auth: AuthContext = Depends(platform_admin)):
    settings = request.app.state.settings
    tenant = _tenant(auth.db, body.tenant_id)
    q = bs.make_quote(auth.db, tenant, bs.get_plan(auth.db, body.plan_key), body.billing_cycle, settings)
    if bs.money(body.amount_inr) != Decimal(q["total"]):
        raise ServiceError(
            f"Amount received must equal the quoted total ₹{q['total']}",
            code="amount_mismatch",
            details={"expected": q["total"], "quote": q},
        )
    p = _manual_payment(auth.db, tenant, q, body, auth.user.id)
    auth.db.commit()
    return bs.payment_view(p)


class ConfirmIn(BaseModel):
    self_confirm: bool = False  # the admin who recorded it confirms it too (audited)


@platform_billing.post("/payments/{payment_id}/confirm")
def platform_confirm(
    payment_id: uuid.UUID, body: ConfirmIn, request: Request, auth: AuthContext = Depends(platform_admin)
):
    p = auth.db.get(Payment, payment_id)
    if p is None:
        raise HTTPException(404, "Payment not found")
    if p.provider != "manual":
        raise ServiceError("Gateway payments are confirmed by the gateway, not by hand", code="not_manual")
    if p.status == "paid":
        return {"status": "paid", "payment": bs.payment_view(p), "invoice_id": str(p.invoice_id)}
    if p.recorded_by == auth.user.id and not body.self_confirm:
        raise ServiceError(
            "The admin who recorded this payment cannot confirm it; another admin must, or pass self_confirm",
            code="maker_checker",
        )
    inv = bs.activate_payment(auth.db, p, actor_id=auth.user.id, settings=request.app.state.settings)
    if p.recorded_by == auth.user.id:
        bs.audit(auth.db, p.tenant_id, "billing.self_confirm", actor_id=auth.user.id, record_id=p.id)
    auth.db.commit()
    return {"status": "paid", "payment": bs.payment_view(p), "invoice": bs.invoice_view(inv)}


class ReasonIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@platform_billing.post("/payments/{payment_id}/reject")
def platform_reject(payment_id: uuid.UUID, body: ReasonIn, auth: AuthContext = Depends(platform_admin)):
    p = auth.db.get(Payment, payment_id)
    if p is None:
        raise HTTPException(404, "Payment not found")
    if p.status == "paid":
        raise ServiceError("A paid payment cannot be rejected; issue a credit note instead", code="payment_closed")
    p.status, p.failure_reason = "rejected", body.reason
    bs.audit(
        auth.db,
        p.tenant_id,
        "billing.payment_reject",
        actor_id=auth.user.id,
        record_id=p.id,
        details={"reason": body.reason},
    )
    auth.db.commit()
    return bs.payment_view(p)


@platform_billing.get("/invoices")
def platform_invoices(tenant_id: uuid.UUID | None = None, auth: AuthContext = Depends(platform_admin)):
    stmt = select(Invoice)
    if tenant_id:
        stmt = stmt.where(Invoice.tenant_id == tenant_id)
    return [bs.invoice_view(i) for i in auth.db.scalars(stmt.order_by(Invoice.created_at.desc()).limit(1000))]


@platform_billing.get("/invoices/{invoice_id}/download")
def platform_download(
    invoice_id: uuid.UUID, format: Literal["pdf", "html"] = "pdf", auth: AuthContext = Depends(platform_admin)
):
    inv = auth.db.get(Invoice, invoice_id)
    if inv is None:
        raise HTTPException(404, "Invoice not found")
    return _download(auth.db, inv, format)


@platform_billing.post("/invoices/{invoice_id}/credit-note", status_code=201)
def platform_credit_note(
    invoice_id: uuid.UUID, body: ReasonIn, request: Request, auth: AuthContext = Depends(platform_admin)
):
    inv = auth.db.get(Invoice, invoice_id)
    if inv is None:
        raise HTTPException(404, "Invoice not found")
    cn = bs.issue_credit_note(auth.db, inv, body.reason, actor_id=auth.user.id, settings=request.app.state.settings)
    auth.db.commit()
    return bs.invoice_view(cn)


class SubscriptionActionIn(BaseModel):
    action: Literal["suspend", "reinstate", "extend"]
    reason: str = Field(min_length=3, max_length=500)
    days: int | None = Field(None, ge=1, le=366)


@platform_billing.post("/tenants/{tenant_id}/subscription")
def platform_subscription(
    tenant_id: uuid.UUID, body: SubscriptionActionIn, auth: AuthContext = Depends(platform_admin)
):
    _tenant(auth.db, tenant_id)
    sub = bs.latest_subscription(auth.db, tenant_id)
    if sub is None:
        raise HTTPException(404, "No subscription")
    if body.action == "suspend":
        sub.status, sub.suspended_reason = SubscriptionStatus.suspended, body.reason
    elif body.action == "reinstate":
        sub.status = SubscriptionStatus.active if sub.period_start else SubscriptionStatus.trial
        sub.suspended_reason = None
    else:
        if not body.days:
            raise ServiceError("days is required to extend", code="invalid_value")
        base = max(bs.aware(sub.current_period_end), utcnow())
        sub.current_period_end = base + dt.timedelta(days=body.days)
    bs.audit(
        auth.db,
        tenant_id,
        f"billing.subscription_{body.action}",
        actor_id=auth.user.id,
        record_id=sub.id,
        details={"reason": body.reason, "days": body.days},
    )
    auth.db.commit()
    return {"plan_key": sub.plan_key, "status": sub.status.value, **bs.subscription_state(sub)}


@platform_billing.post("/reminders/run")
def platform_reminders(request: Request, auth: AuthContext = Depends(platform_admin)):
    sent = send_renewal_reminders(request.app.state.sessionmaker, mode=request.app.state.settings.deployment_mode)
    return {"sent": sent}


@platform_billing.get("/subscriptions")
def platform_subscriptions(auth: AuthContext = Depends(platform_admin)):
    out = []
    for sub in auth.db.scalars(select(Subscription).order_by(Subscription.current_period_end)):
        out.append(
            {
                "tenant_id": str(sub.tenant_id),
                "plan_key": sub.plan_key,
                "status": sub.status.value,
                "credit_inr": str(bs.money(sub.credit_inr)),
                **bs.subscription_state(sub),
            }
        )
    return out
