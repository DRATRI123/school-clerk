"""SaaS billing (Part 20): buyer profile, payments, GST invoices / credit notes, reminders.

Billing belongs to the *tenant* (the paying account), not to a workspace: a professional
clerk with five workspaces has one subscription and one set of invoices. These rows are
server-authoritative and never synchronised to desktop nodes, so they are plain
``TenantScoped`` tables (isolation still enforced by the session hooks in ``core/db.py``)
written only by :mod:`app.billing.service`, which audits every change.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import Date, Integer, Numeric, String, Text, UniqueConstraint, event, inspect
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TenantScoped, utcnow


class BillingProfile(TenantScoped, Base):
    """Buyer details printed on invoices. GSTIN is optional (unregistered schools)."""

    __tablename__ = "billing_profiles"
    __table_args__ = (UniqueConstraint("tenant_id", name="uq_billing_profile_tenant"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    legal_name: Mapped[str] = mapped_column(String(300))
    gstin: Mapped[str | None] = mapped_column(String(15))
    state_code: Mapped[str] = mapped_column(String(2))  # GST state code, e.g. "24" = Gujarat
    address: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(String(254))
    updated_by: Mapped[uuid.UUID | None]
    updated_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class Payment(TenantScoped, Base):
    """One attempt to pay for a plan period. ``status``: created (gateway order open),
    pending (manual reference waiting for confirmation, or gateway authorised but not
    captured), paid, failed, rejected. Activation happens once per payment."""

    __tablename__ = "billing_payments"
    __table_args__ = (UniqueConstraint("provider", "provider_payment_id", name="uq_billing_payment_provider_id"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(20))  # razorpay | manual | credit
    status: Mapped[str] = mapped_column(String(20), default="created", index=True)
    plan_key: Mapped[str] = mapped_column(String(50))
    billing_cycle: Mapped[str] = mapped_column(String(10))
    amount_inr: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    provider_order_id: Mapped[str | None] = mapped_column(String(100), index=True)
    provider_payment_id: Mapped[str | None] = mapped_column(String(150))
    method: Mapped[str | None] = mapped_column(String(30))  # bank_transfer, cheque, upi, card, ...
    reference: Mapped[str | None] = mapped_column(String(100))  # UTR / cheque number / UPI ref
    paid_on: Mapped[dt.date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(Text)
    quote: Mapped[dict] = mapped_column(default=dict)  # price, credit, taxes at checkout time
    recorded_by: Mapped[uuid.UUID | None]
    confirmed_by: Mapped[uuid.UUID | None]
    confirmed_at: Mapped[dt.datetime | None]
    failure_reason: Mapped[str | None] = mapped_column(String(500))
    invoice_id: Mapped[uuid.UUID | None]
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class Invoice(TenantScoped, Base):
    """GST tax invoice or credit note. Immutable once issued: only the cancellation
    link fields may change (see the ``before_update`` guard below)."""

    __tablename__ = "billing_invoices"
    __table_args__ = (UniqueConstraint("seller_key", "doc_type", "number", name="uq_billing_invoice_number"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    doc_type: Mapped[str] = mapped_column(String(20))  # invoice | credit_note
    number: Mapped[str] = mapped_column(String(40))
    seller_key: Mapped[str] = mapped_column(String(20))  # seller GSTIN (or "UNREGISTERED")
    financial_year: Mapped[str] = mapped_column(String(7))  # 2026-27
    seq: Mapped[int] = mapped_column(Integer)
    issue_date: Mapped[dt.date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="issued")  # issued | cancelled
    seller: Mapped[dict] = mapped_column(default=dict)
    buyer: Mapped[dict] = mapped_column(default=dict)
    place_of_supply: Mapped[str] = mapped_column(String(2))
    plan_key: Mapped[str] = mapped_column(String(50))
    plan_name: Mapped[str] = mapped_column(String(100))
    billing_cycle: Mapped[str] = mapped_column(String(10))
    period_start: Mapped[dt.date | None] = mapped_column(Date)
    period_end: Mapped[dt.date | None] = mapped_column(Date)
    sac: Mapped[str | None] = mapped_column(String(10))
    lines: Mapped[list] = mapped_column(default=list)
    taxable_value: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    cgst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0)
    cgst: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    sgst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0)
    sgst: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    igst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0)
    igst: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    amount_in_words: Mapped[str] = mapped_column(String(500))
    amount_in_words_gu: Mapped[str | None] = mapped_column(String(500))
    tax_rule: Mapped[dict] = mapped_column(default=dict)  # pack key/version/status used
    payment_id: Mapped[uuid.UUID | None]
    original_invoice_id: Mapped[uuid.UUID | None]  # credit note -> invoice it cancels
    credit_note_id: Mapped[uuid.UUID | None]  # invoice -> its credit note
    cancel_reason: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[uuid.UUID | None]
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class InvoiceImmutable(Exception):
    pass


# Fields that may change after issue: only the link to the credit note that cancels it.
_MUTABLE_AFTER_ISSUE = {"status", "credit_note_id", "cancel_reason"}


@event.listens_for(Invoice, "before_update")
def _invoice_is_immutable(mapper, connection, target: Invoice) -> None:
    state = inspect(target)
    changed = {a.key for a in state.attrs if a.history.has_changes()}
    if changed - _MUTABLE_AFTER_ISSUE:
        raise InvoiceImmutable(f"Issued invoices cannot be changed ({', '.join(sorted(changed))})")
    status = state.attrs.status.history
    if status.has_changes() and (status.deleted or [None])[0] == "cancelled":
        raise InvoiceImmutable("A cancelled invoice cannot be reinstated")


@event.listens_for(Invoice, "before_delete")
def _invoice_never_deleted(mapper, connection, target: Invoice) -> None:
    raise InvoiceImmutable("Invoices are never deleted; issue a credit note")


class InvoiceSequence(Base):
    """Gap-free counter per seller, document type and financial year (row-locked)."""

    __tablename__ = "billing_invoice_sequences"
    __table_args__ = (UniqueConstraint("seller_key", "doc_type", "financial_year", name="uq_billing_sequence"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    seller_key: Mapped[str] = mapped_column(String(20))
    doc_type: Mapped[str] = mapped_column(String(20))
    financial_year: Mapped[str] = mapped_column(String(7))
    last_number: Mapped[int] = mapped_column(Integer, default=0)


class BillingReminder(TenantScoped, Base):
    """A renewal reminder already sent for one subscription period and threshold."""

    __tablename__ = "billing_reminders"
    __table_args__ = (
        UniqueConstraint("subscription_id", "period_end", "days_before", name="uq_billing_reminder_once"),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    subscription_id: Mapped[uuid.UUID] = mapped_column(index=True)
    period_end: Mapped[dt.date] = mapped_column(Date)
    days_before: Mapped[int] = mapped_column(Integer)
    recipients: Mapped[int] = mapped_column(Integer, default=0)
    sent_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class WebhookEvent(Base):
    """Gateway webhook deliveries already processed (by the gateway's event id)."""

    __tablename__ = "billing_webhook_events"
    __table_args__ = (UniqueConstraint("provider", "event_id", name="uq_billing_webhook_event"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(20))
    event_id: Mapped[str] = mapped_column(String(100))
    event: Mapped[str] = mapped_column(String(60))
    result: Mapped[str | None] = mapped_column(String(60))
    received_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
