"""Pension and retirement: rule packs (configuration) and pension cases (worksheets)."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import Date, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.domain import Syncable


class RulePack(Syncable, Base):
    """A versioned, effective-dated set of pension rules for one scheme and State.

    The whole calculation lives in ``definition`` (parameters, inputs, formula rules,
    document checklist, GR references), so rule changes are data edits that go through
    approval, never code changes. An approved pack is frozen; changes need a new version.
    """

    __tablename__ = "rule_packs"
    key: Mapped[str] = mapped_column(String(63), index=True)
    pack_version: Mapped[int] = mapped_column(Integer, default=1)
    name_en: Mapped[str] = mapped_column(String(300))
    name_gu: Mapped[str | None] = mapped_column(String(300))
    scheme: Mapped[str] = mapped_column(String(20))  # OPS, NPS, ...
    state: Mapped[str] = mapped_column(String(10), default="GJ")
    effective_from: Mapped[dt.date] = mapped_column(Date)
    effective_to: Mapped[dt.date | None] = mapped_column(Date)
    definition: Mapped[dict] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft, approved, retired
    approved_by: Mapped[uuid.UUID | None]
    approved_at: Mapped[dt.datetime | None]
    approval_note: Mapped[str | None] = mapped_column(Text)


class PensionCase(Syncable, Base):
    """Retirement worksheet for one employee, calculated with one rule-pack version."""

    __tablename__ = "pension_cases"
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("employees.id"), index=True)
    rule_pack_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rule_packs.id"), index=True)
    rule_pack_version: Mapped[int] = mapped_column(Integer)
    retirement_type: Mapped[str] = mapped_column(String(30), default="superannuation")
    inputs: Mapped[dict] = mapped_column(default=dict)
    # {rule_key: {"value": ..., "reason": "...", "by": user_id, "at": iso}}
    overrides: Mapped[dict] = mapped_column(default=dict)
    # {doc_key: {"received": bool, "note": "...", "file_id": ...}}
    checklist: Mapped[dict] = mapped_column(default=dict)
    computed: Mapped[dict] = mapped_column(default=dict)
    calculation_trace: Mapped[list] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft, verified
    verified_by: Mapped[uuid.UUID | None]
    verified_at: Mapped[dt.datetime | None]
    remarks: Mapped[str | None] = mapped_column(Text)
