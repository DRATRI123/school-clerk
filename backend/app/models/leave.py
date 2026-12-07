"""Leave: policies (configuration), applications, openings and adjustments."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import Date, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.domain import Syncable


class LeavePolicy(Syncable, Base):
    """Leave types and their credit/debit rules. Approved policies are frozen."""

    __tablename__ = "leave_policies"
    key: Mapped[str] = mapped_column(String(63), index=True)
    policy_version: Mapped[int] = mapped_column(Integer, default=1)
    name_en: Mapped[str] = mapped_column(String(300))
    name_gu: Mapped[str | None] = mapped_column(String(300))
    state: Mapped[str] = mapped_column(String(10), default="GJ")
    effective_from: Mapped[dt.date] = mapped_column(Date)
    definition: Mapped[dict] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft, approved, retired
    approved_by: Mapped[uuid.UUID | None]
    approved_at: Mapped[dt.datetime | None]
    approval_note: Mapped[str | None] = mapped_column(Text)


class LeaveApplication(Syncable, Base):
    __tablename__ = "leave_applications"
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("employees.id"), index=True)
    leave_type: Mapped[str] = mapped_column(String(40))
    from_date: Mapped[dt.date] = mapped_column(Date, index=True)
    to_date: Mapped[dt.date] = mapped_column(Date)
    days: Mapped[Decimal] = mapped_column(Numeric(7, 1))
    reason: Mapped[str | None] = mapped_column(Text)
    # submitted → approved / rejected; approved → cancelled
    status: Mapped[str] = mapped_column(String(20), default="submitted")
    entered_by: Mapped[uuid.UUID | None]
    decided_by: Mapped[uuid.UUID | None]
    decided_at: Mapped[dt.datetime | None]
    decision_note: Mapped[str | None] = mapped_column(Text)
    order_number: Mapped[str | None] = mapped_column(String(100))
    service_event_id: Mapped[uuid.UUID | None]


class LeaveAdjustment(Syncable, Base):
    """Opening balance (kind=opening sets the balance) or a +/- correction."""

    __tablename__ = "leave_adjustments"
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("employees.id"), index=True)
    leave_type: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(20), default="adjustment")  # opening, adjustment
    on_date: Mapped[dt.date] = mapped_column(Date)
    days: Mapped[Decimal] = mapped_column(Numeric(7, 1))
    reason: Mapped[str] = mapped_column(Text)
