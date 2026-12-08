"""Subscription lifecycle, quotes with pro-rata credit, GST invoices and credit notes.

Lifecycle (``subscription_state``)::

    trial ──pay──► active (paid till current_period_end)
      │               │ period ends
      ▼               ▼
    grace (read-only: writes answer 402 "subscription_expired" except billing,
           members, notifications and exports; reads allowed) for ``grace_days``
      ▼
    expired (still read-only; data is kept)          suspended (by the product owner)

Money is ``Decimal`` throughout. The GST rate, SAC, numbering format, grace days,
reminder days and pro-rata rule come from the billing pack (``packs/*.json``, DRAFT,
VERIFY) - never from code.
"""

from __future__ import annotations

import calendar
import datetime as dt
import json
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.documents.formatting import rupees_in_words
from app.models import (
    AuditEvent,
    BillingProfile,
    Invoice,
    InvoiceSequence,
    Payment,
    Plan,
    Subscription,
    SubscriptionStatus,
    Tenant,
)
from app.school_admin.words import gu_number_in_words
from app.sync.service import ServiceError

PACK_DIR = Path(__file__).parent / "packs"
IST = ZoneInfo("Asia/Kolkata")
CENT = Decimal("0.01")
CYCLES = ("monthly", "yearly")

NOTICE_EN = (
    "Prices, the GST rate (18%), the SAC code and the invoice format are placeholders "
    "awaiting confirmation (VERIFY). Invoices issued now are for testing until confirmed."
)
NOTICE_GU = (
    "કિંમતો, GST દર (18%), SAC કોડ અને ઇન્વૉઇસ ફૉર્મેટ હજી ચકાસવાના બાકી છે (VERIFY). "
    "ખાતરી થાય ત્યાં સુધી બનેલાં ઇન્વૉઇસ ચકાસણી માટે છે."
)


class BillingError(ServiceError):
    code = "billing_error"


class SubscriptionBlocked(ServiceError):
    status = 402
    code = "subscription_expired"


# --------------------------------------------------------------- helpers ----
@lru_cache
def load_pack() -> dict:
    files = sorted(PACK_DIR.glob("*.json"))
    return json.loads(files[0].read_text(encoding="utf-8"))


def pack_info(pack: dict | None = None) -> dict:
    pack = pack or load_pack()
    return {"key": pack["key"], "version": pack["version"], "status": pack["status"]}


def D(value) -> Decimal:
    if value is None:
        return Decimal("0")
    return value if isinstance(value, Decimal) else Decimal(str(value))


def money(value) -> Decimal:
    return D(value).quantize(CENT, rounding=ROUND_HALF_UP)


def aware(ts: dt.datetime | None) -> dt.datetime | None:
    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=dt.UTC)


def ist_date(ts: dt.datetime) -> dt.date:
    return aware(ts).astimezone(IST).date()


def financial_year(d: dt.date, start_month: int = 4) -> str:
    start = d.year if d.month >= start_month else d.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def add_months(ts: dt.datetime, months: int) -> dt.datetime:
    m = ts.month - 1 + months
    year, month = ts.year + m // 12, m % 12 + 1
    day = min(ts.day, calendar.monthrange(year, month)[1])
    return ts.replace(year=year, month=month, day=day)


def amount_in_words_gu(amount: Decimal) -> str:
    """Gujarati amount in words (wording VERIFY): રૂપિયા એક હજાર એકસો એંસી પૂરા."""
    amt = money(amount)
    rupees = int(amt)
    paise = int((amt - rupees) * 100)
    text = "રૂપિયા " + gu_number_in_words(rupees)
    if paise:
        text += " અને " + gu_number_in_words(paise) + " પૈસા"
    return text + " પૂરા"


def audit(db: Session, tenant_id, action: str, *, actor_id=None, record_id=None, details=None, workspace_id=None):
    db.add(
        AuditEvent(
            tenant_id=tenant_id,
            workspace_id=workspace_id,
            actor_id=actor_id,
            action=action,
            entity="billing",
            record_id=record_id,
            details=details or {},
        )
    )


def latest_subscription(db: Session, tenant_id) -> Subscription | None:
    return db.scalars(
        select(Subscription).where(Subscription.tenant_id == tenant_id).order_by(Subscription.created_at.desc())
    ).first()


def get_plan(db: Session, key: str) -> Plan:
    plan = db.scalars(select(Plan).where(Plan.key == key)).first()
    if plan is None or not plan.active:
        raise BillingError(f"Unknown plan '{key}'", code="unknown_plan")
    return plan


def plan_price(plan: Plan, cycle: str) -> Decimal:
    if cycle not in CYCLES:
        raise BillingError("Billing cycle must be monthly or yearly", code="invalid_value")
    return money(plan.price_yearly_inr if cycle == "yearly" else plan.price_monthly_inr)


# ------------------------------------------------------------ lifecycle -----
def subscription_state(sub: Subscription | None, now: dt.datetime | None = None, pack: dict | None = None) -> dict:
    pack = pack or load_pack()
    now = now or utcnow()
    if sub is None:
        return {"state": "none", "writes_allowed": True, "days_left": None, "grace_until": None}
    end = aware(sub.current_period_end)
    grace_until = end + dt.timedelta(days=int(pack["grace_days"]))
    days_left = (ist_date(end) - ist_date(now)).days
    base = {"days_left": days_left, "grace_until": grace_until.isoformat(), "period_end": end.isoformat()}
    if sub.status == SubscriptionStatus.suspended:
        return {**base, "state": "suspended", "writes_allowed": False}
    if sub.status == SubscriptionStatus.cancelled:
        return {**base, "state": "cancelled", "writes_allowed": False}
    if end > now:
        state = "trial" if sub.status == SubscriptionStatus.trial else "active"
        return {**base, "state": state, "writes_allowed": True}
    return {**base, "state": "grace" if now < grace_until else "expired", "writes_allowed": False}


def write_allowed_path(path: str, pack: dict | None = None) -> bool:
    pack = pack or load_pack()
    if any(path == p or path.startswith(p.rstrip("/") + "/") for p in pack["write_allowed_paths"]):
        return True
    return any(path.endswith(s) for s in pack["write_allowed_suffixes"])


def enforce_subscription(db: Session, tenant_id, method: str, path: str, mode: str) -> None:
    """Called for every workspace request. Reads are always allowed; writes need a live
    subscription unless the path is on the pack's allow-list (billing, exports, ...)."""
    if mode != "cloud" or method in ("GET", "HEAD", "OPTIONS"):
        return
    sub = latest_subscription(db, tenant_id)
    state = subscription_state(sub)
    if state["writes_allowed"] or write_allowed_path(path):
        return
    pack = load_pack()
    if state["state"] == "suspended":
        raise SubscriptionBlocked(
            "This account is suspended by the product owner. Data can be viewed and exported; "
            "contact support to restore editing.",
            code="subscription_suspended",
            details={"state": "suspended", "notice_gu": "ખાતું સ્થગિત છે. ડેટા જોઈ અને નિકાસ કરી શકાય છે."},
        )
    raise SubscriptionBlocked(
        "Your subscription has expired. Data can be viewed and exported; renew under "
        "Settings → Subscription & billing to continue editing.",
        details={
            **state,
            "grace_days": pack["grace_days"],
            "notice_gu": "આપનું સબ્સ્ક્રિપ્શન પૂરું થયું છે. ડેટા જોઈ અને નિકાસ કરી શકાય છે; "
            "ફેરફાર ચાલુ રાખવા સેટિંગ્સ → સબ્સ્ક્રિપ્શન અને બિલિંગમાં નવીકરણ કરો.",
        },
    )


# ----------------------------------------------------------------- tax ------
def compute_tax(taxable: Decimal, seller_state: str, buyer_state: str, pack: dict | None = None) -> dict:
    """CGST + SGST when the place of supply is the seller's State, IGST otherwise.
    Each tax is rounded half-up to the paisa (rates are pack data, VERIFY)."""
    pack = pack or load_pack()
    taxable = money(taxable)
    zero = Decimal("0.00")
    out = {"taxable_value": taxable, "intra_state": seller_state == buyer_state}
    out.update(cgst_rate=zero, cgst=zero, sgst_rate=zero, sgst=zero, igst_rate=zero, igst=zero)
    if out["intra_state"]:
        c, s = D(pack["intra_state"]["cgst_percent"]), D(pack["intra_state"]["sgst_percent"])
        out.update(cgst_rate=c, cgst=money(taxable * c / 100), sgst_rate=s, sgst=money(taxable * s / 100))
    else:
        i = D(pack["inter_state"]["igst_percent"])
        out.update(igst_rate=i, igst=money(taxable * i / 100))
    out["total"] = money(taxable + out["cgst"] + out["sgst"] + out["igst"])
    return out


def seller_snapshot(settings, pack: dict | None = None) -> dict:
    pack = pack or load_pack()
    code = settings.billing_seller_state_code
    return {
        "name": settings.billing_seller_name,
        "gstin": settings.billing_seller_gstin,
        "state_code": code,
        "state_name": pack["state_codes"].get(code, code),
        "address": settings.billing_seller_address,
    }


def buyer_snapshot(db: Session, tenant: Tenant, settings, pack: dict | None = None) -> dict:
    pack = pack or load_pack()
    prof = db.scalars(select(BillingProfile).where(BillingProfile.tenant_id == tenant.id)).first()
    if prof is not None:
        code = prof.gstin[:2] if prof.gstin else prof.state_code
        name, gstin, address, email = prof.legal_name, prof.gstin, prof.address, prof.email
    else:
        code = pack["tenant_state_to_gst_code"].get(tenant.state_code, settings.billing_seller_state_code)
        name, gstin, address, email = tenant.name, None, None, None
    return {
        "name": name,
        "gstin": gstin,
        "state_code": code,
        "state_name": pack["state_codes"].get(code, code),
        "address": address,
        "email": email,
    }


# ----------------------------------------------------------- quotes ---------
def prorata_credit(sub: Subscription | None, now: dt.datetime) -> tuple[Decimal, dict]:
    """Unused part of the current *paid* period: remaining days x daily rate."""
    if sub is None or sub.status != SubscriptionStatus.active or not sub.period_amount_inr or not sub.period_start:
        return Decimal("0.00"), {}
    end = aware(sub.current_period_end)
    if end <= now:
        return Decimal("0.00"), {}
    total_days = (ist_date(end) - ist_date(sub.period_start)).days
    remaining = (ist_date(end) - ist_date(now)).days
    if total_days <= 0 or remaining <= 0:
        return Decimal("0.00"), {}
    daily = D(sub.period_amount_inr) / total_days
    credit = money(daily * remaining)
    return credit, {
        "remaining_days": remaining,
        "period_days": total_days,
        "daily_rate": str(money(daily)),
        "period_amount": str(money(sub.period_amount_inr)),
        "from_plan": sub.plan_key,
    }


def change_kind(sub: Subscription | None, plan: Plan, cycle: str, current_plan: Plan | None, now) -> str:
    if sub is None or sub.status != SubscriptionStatus.active or aware(sub.current_period_end) <= now:
        return "new"
    if sub.plan_key == plan.key and sub.billing_cycle == cycle:
        return "renewal"
    if sub.plan_key == plan.key:
        return "cycle_change"
    old = D(current_plan.price_yearly_inr) if current_plan else Decimal("0")
    return "upgrade" if D(plan.price_yearly_inr) >= old else "downgrade"


def make_quote(db: Session, tenant: Tenant, plan: Plan, cycle: str, settings, now: dt.datetime | None = None) -> dict:
    pack = load_pack()
    now = now or utcnow()
    sub = latest_subscription(db, tenant.id)
    current_plan = db.scalars(select(Plan).where(Plan.key == sub.plan_key)).first() if sub else None
    kind = change_kind(sub, plan, cycle, current_plan, now)
    price = plan_price(plan, cycle)
    if price <= 0:
        raise BillingError("This plan has no price set; contact the product owner", code="plan_not_priced")
    balance = money(sub.credit_inr) if sub is not None and sub.credit_inr else Decimal("0.00")
    prorata, prorata_detail = Decimal("0.00"), {}
    if kind in pack["proration"]["applies_to"]:
        prorata, prorata_detail = prorata_credit(sub, now)
    balance_used = min(balance, price)
    prorata_used = min(prorata, price - balance_used)
    applied = balance_used + prorata_used
    carry = prorata - prorata_used if pack["proration"].get("carry_forward_excess") else Decimal("0.00")
    taxable = price - applied
    seller = seller_snapshot(settings, pack)
    buyer = buyer_snapshot(db, tenant, settings, pack)
    tax = compute_tax(taxable, seller["state_code"], buyer["state_code"], pack)
    start = aware(sub.current_period_end) if kind == "renewal" else now
    months = int(pack["cycles"][cycle]["months"])
    return {
        "kind": kind,
        "plan_key": plan.key,
        "plan_name": plan.name_en,
        "plan_name_gu": plan.name_gu,
        "billing_cycle": cycle,
        "price": str(price),
        "credit_balance_used": str(balance_used),
        "prorata_credit": str(prorata),
        "prorata_used": str(prorata_used),
        "prorata": prorata_detail,
        "credit_applied": str(applied),
        "credit_carried_forward": str(carry),
        "taxable_value": str(tax["taxable_value"]),
        "intra_state": tax["intra_state"],
        **{k: str(tax[k]) for k in ("cgst_rate", "cgst", "sgst_rate", "sgst", "igst_rate", "igst")},
        "total": str(tax["total"]),
        "period_start": ist_date(start).isoformat(),
        "period_end": ist_date(add_months(start, months)).isoformat(),
        "seller_state": seller["state_code"],
        "buyer_state": buyer["state_code"],
        "rules": pack_info(pack),
        "notice_en": NOTICE_EN,
        "notice_gu": NOTICE_GU,
    }


# ------------------------------------------------------------- invoices -----
def next_number(db: Session, seller_key: str, doc_type: str, fy: str) -> int:
    """Next number in the seller's sequence for the financial year. The counter row is
    locked (FOR UPDATE on PostgreSQL), so two concurrent issues cannot share a number."""

    def load():
        return db.scalars(
            select(InvoiceSequence)
            .where(
                InvoiceSequence.seller_key == seller_key,
                InvoiceSequence.doc_type == doc_type,
                InvoiceSequence.financial_year == fy,
            )
            .with_for_update()
        ).first()

    seq = load()
    if seq is None:
        sp = db.begin_nested()
        try:
            seq = InvoiceSequence(seller_key=seller_key, doc_type=doc_type, financial_year=fy, last_number=0)
            db.add(seq)
            db.flush()
            sp.commit()
        except IntegrityError:
            sp.rollback()
            seq = load()
    seq.last_number += 1
    db.flush()
    return seq.last_number


def format_number(doc_type: str, fy: str, seq: int, pack: dict | None = None) -> str:
    n = (pack or load_pack())["numbering"]
    prefix = n["credit_note_prefix"] if doc_type == "credit_note" else n["invoice_prefix"]
    return n["format"].format(prefix=prefix, fy=fy, seq=seq)


def _new_document(db: Session, doc_type: str, seller: dict, issue_date: dt.date, pack: dict) -> tuple[str, str, int]:
    seller_key = seller["gstin"] or "UNREGISTERED"
    fy = financial_year(issue_date, int(pack["numbering"]["financial_year_start_month"]))
    seq = next_number(db, seller_key, doc_type, fy)
    return seller_key, fy, seq


def issue_invoice(
    db: Session,
    *,
    tenant: Tenant,
    payment: Payment,
    period_start: dt.datetime,
    period_end: dt.datetime,
    actor_id,
    settings,
    now: dt.datetime,
) -> Invoice:
    pack = load_pack()
    q = payment.quote
    seller = seller_snapshot(settings, pack)
    buyer = buyer_snapshot(db, tenant, settings, pack)
    tax = compute_tax(D(q["taxable_value"]), seller["state_code"], buyer["state_code"], pack)
    issue_date = ist_date(now)
    seller_key, fy, seq = _new_document(db, "invoice", seller, issue_date, pack)
    ps, pe = ist_date(period_start), ist_date(period_end)
    lines = [
        {
            "description": f"{q['plan_name']} plan ({payment.billing_cycle}) "
            f"{ps.strftime('%d/%m/%Y')} to {pe.strftime('%d/%m/%Y')}",
            "sac": pack["sac"],
            "amount": q["price"],
        }
    ]
    if D(q["credit_applied"]) > 0:
        lines.append(
            {
                "description": "Less: credit for unused period / balance",
                "sac": pack["sac"],
                "amount": f"-{q['credit_applied']}",
            }
        )
    inv = Invoice(
        tenant_id=tenant.id,
        doc_type="invoice",
        number=format_number("invoice", fy, seq, pack),
        seller_key=seller_key,
        financial_year=fy,
        seq=seq,
        issue_date=issue_date,
        status="issued",
        seller=seller,
        buyer=buyer,
        place_of_supply=buyer["state_code"],
        plan_key=q["plan_key"],
        plan_name=q["plan_name"],
        billing_cycle=payment.billing_cycle,
        period_start=ps,
        period_end=pe,
        sac=pack["sac"],
        lines=lines,
        taxable_value=tax["taxable_value"],
        cgst_rate=tax["cgst_rate"],
        cgst=tax["cgst"],
        sgst_rate=tax["sgst_rate"],
        sgst=tax["sgst"],
        igst_rate=tax["igst_rate"],
        igst=tax["igst"],
        total=tax["total"],
        amount_in_words=rupees_in_words(tax["total"]),
        amount_in_words_gu=amount_in_words_gu(tax["total"]),
        tax_rule=pack_info(pack),
        payment_id=payment.id,
        created_by=actor_id,
        created_at=now,
    )
    db.add(inv)
    db.flush()
    audit(db, tenant.id, "billing.invoice_issue", actor_id=actor_id, record_id=inv.id, details={"number": inv.number})
    return inv


def issue_credit_note(db: Session, invoice: Invoice, reason: str, *, actor_id, settings, now=None) -> Invoice:
    """Cancel an issued invoice in full. The invoice itself never changes except for
    the link to this credit note and its status."""
    now = now or utcnow()
    if invoice.doc_type != "invoice":
        raise BillingError("Only invoices can be credited", code="invalid_value")
    if invoice.status != "issued" or invoice.credit_note_id is not None:
        raise BillingError("This invoice is already cancelled", code="already_cancelled")
    pack = load_pack()
    issue_date = ist_date(now)
    seller_key, fy, seq = _new_document(db, "credit_note", invoice.seller, issue_date, pack)
    cn = Invoice(
        tenant_id=invoice.tenant_id,
        doc_type="credit_note",
        number=format_number("credit_note", fy, seq, pack),
        seller_key=seller_key,
        financial_year=fy,
        seq=seq,
        issue_date=issue_date,
        status="issued",
        seller=invoice.seller,
        buyer=invoice.buyer,
        place_of_supply=invoice.place_of_supply,
        plan_key=invoice.plan_key,
        plan_name=invoice.plan_name,
        billing_cycle=invoice.billing_cycle,
        period_start=invoice.period_start,
        period_end=invoice.period_end,
        sac=invoice.sac,
        lines=[
            {
                "description": f"Cancellation of invoice {invoice.number} dated "
                f"{invoice.issue_date.strftime('%d/%m/%Y')}: {reason}",
                "sac": invoice.sac,
                "amount": str(invoice.taxable_value),
            }
        ],
        taxable_value=invoice.taxable_value,
        cgst_rate=invoice.cgst_rate,
        cgst=invoice.cgst,
        sgst_rate=invoice.sgst_rate,
        sgst=invoice.sgst,
        igst_rate=invoice.igst_rate,
        igst=invoice.igst,
        total=invoice.total,
        amount_in_words=rupees_in_words(invoice.total),
        amount_in_words_gu=amount_in_words_gu(D(invoice.total)),
        tax_rule=invoice.tax_rule,
        payment_id=invoice.payment_id,
        original_invoice_id=invoice.id,
        cancel_reason=reason,
        created_by=actor_id,
        created_at=now,
    )
    db.add(cn)
    db.flush()
    invoice.status = "cancelled"
    invoice.credit_note_id = cn.id
    invoice.cancel_reason = reason
    db.flush()
    audit(
        db,
        invoice.tenant_id,
        "billing.credit_note",
        actor_id=actor_id,
        record_id=cn.id,
        details={"number": cn.number, "invoice": invoice.number, "reason": reason},
    )
    return cn


# ------------------------------------------------------------- payments -----
def new_payment(db: Session, tenant: Tenant, quote: dict, *, provider: str, recorded_by=None, **fields) -> Payment:
    p = Payment(
        tenant_id=tenant.id,
        provider=provider,
        plan_key=quote["plan_key"],
        billing_cycle=quote["billing_cycle"],
        amount_inr=D(quote["total"]),
        quote=quote,
        recorded_by=recorded_by,
        created_at=utcnow(),
        **fields,
    )
    db.add(p)
    db.flush()
    return p


def activate_payment(db: Session, payment: Payment, *, actor_id, settings, now: dt.datetime | None = None) -> Invoice:
    """Mark a verified payment paid, extend or change the subscription and issue the
    invoice. Idempotent: a payment already paid returns its invoice unchanged."""
    now = now or utcnow()
    db.flush()
    db.refresh(payment, with_for_update=True)
    if payment.status == "paid":
        return db.get(Invoice, payment.invoice_id)
    if payment.status in ("rejected", "failed"):
        raise BillingError(f"Payment is {payment.status}", code="payment_closed")
    pack = load_pack()
    q = payment.quote
    tenant = db.get(Tenant, payment.tenant_id)
    sub = latest_subscription(db, payment.tenant_id)
    if sub is None:
        sub = Subscription(tenant_id=payment.tenant_id, plan_key=q["plan_key"], status=SubscriptionStatus.active)
        sub.current_period_end = now
        db.add(sub)
    end = aware(sub.current_period_end)
    start = end if q["kind"] == "renewal" and end > now else now
    new_end = add_months(start, int(pack["cycles"][payment.billing_cycle]["months"]))
    balance = money(sub.credit_inr) if sub.credit_inr else Decimal("0.00")
    sub.credit_inr = max(Decimal("0.00"), balance - D(q["credit_balance_used"])) + D(q["credit_carried_forward"])
    sub.plan_key = q["plan_key"]
    sub.billing_cycle = payment.billing_cycle
    sub.status = SubscriptionStatus.active
    sub.period_start = start
    sub.current_period_end = new_end
    sub.period_amount_inr = D(q["price"])
    sub.suspended_reason = None
    payment.status = "paid"
    payment.confirmed_at = now
    payment.confirmed_by = actor_id
    inv = issue_invoice(
        db,
        tenant=tenant,
        payment=payment,
        period_start=start,
        period_end=new_end,
        actor_id=actor_id,
        settings=settings,
        now=now,
    )
    payment.invoice_id = inv.id
    audit(
        db,
        payment.tenant_id,
        "billing.payment_activate",
        actor_id=actor_id,
        record_id=payment.id,
        details={
            "provider": payment.provider,
            "plan": sub.plan_key,
            "paid_till": new_end.isoformat(),
            "invoice": inv.number,
        },
    )
    db.flush()
    return inv


def payment_view(p: Payment) -> dict:
    return {
        "id": str(p.id),
        "provider": p.provider,
        "status": p.status,
        "plan_key": p.plan_key,
        "billing_cycle": p.billing_cycle,
        "amount_inr": str(money(p.amount_inr)),
        "method": p.method,
        "reference": p.reference,
        "paid_on": p.paid_on.isoformat() if p.paid_on else None,
        "provider_order_id": p.provider_order_id,
        "provider_payment_id": p.provider_payment_id,
        "invoice_id": str(p.invoice_id) if p.invoice_id else None,
        "failure_reason": p.failure_reason,
        "recorded_by": str(p.recorded_by) if p.recorded_by else None,
        "confirmed_by": str(p.confirmed_by) if p.confirmed_by else None,
        "created_at": aware(p.created_at).isoformat(),
        "tenant_id": str(p.tenant_id),
    }


def invoice_view(i: Invoice) -> dict:
    return {
        "id": str(i.id),
        "doc_type": i.doc_type,
        "number": i.number,
        "financial_year": i.financial_year,
        "issue_date": i.issue_date.isoformat(),
        "status": i.status,
        "seller": i.seller,
        "buyer": i.buyer,
        "place_of_supply": i.place_of_supply,
        "plan_key": i.plan_key,
        "plan_name": i.plan_name,
        "billing_cycle": i.billing_cycle,
        "period_start": i.period_start.isoformat() if i.period_start else None,
        "period_end": i.period_end.isoformat() if i.period_end else None,
        "sac": i.sac,
        "lines": i.lines,
        **{
            k: str(money(getattr(i, k)))
            for k in ("taxable_value", "cgst_rate", "cgst", "sgst_rate", "sgst", "igst_rate", "igst", "total")
        },
        "amount_in_words": i.amount_in_words,
        "amount_in_words_gu": i.amount_in_words_gu,
        "tax_rule": i.tax_rule,
        "original_invoice_id": str(i.original_invoice_id) if i.original_invoice_id else None,
        "credit_note_id": str(i.credit_note_id) if i.credit_note_id else None,
        "cancel_reason": i.cancel_reason,
        "tenant_id": str(i.tenant_id),
    }
