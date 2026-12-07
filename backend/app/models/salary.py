"""Salary: pay-rule packs (configuration), monthly/arrear runs and their per-employee lines."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import Date, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.domain import Syncable


class SalaryPack(Syncable, Base):
    """Pay matrix, allowance/deduction heads and rates. Approved packs are frozen;
    changes need a new version."""

    __tablename__ = "salary_packs"
    key: Mapped[str] = mapped_column(String(63), index=True)
    pack_version: Mapped[int] = mapped_column(Integer, default=1)
    name_en: Mapped[str] = mapped_column(String(300))
    name_gu: Mapped[str | None] = mapped_column(String(300))
    state: Mapped[str] = mapped_column(String(10), default="GJ")
    effective_from: Mapped[dt.date] = mapped_column(Date)
    effective_to: Mapped[dt.date | None] = mapped_column(Date)
    definition: Mapped[dict] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft, approved, retired
    approved_by: Mapped[uuid.UUID | None]
    approved_at: Mapped[dt.datetime | None]
    approval_note: Mapped[str | None] = mapped_column(Text)


class SalaryRun(Syncable, Base):
    """One pay bill: a school's salary for a month (kind=regular) or an arrear bill."""

    __tablename__ = "salary_runs"
    school_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("schools.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="regular")  # regular, arrear
    year: Mapped[int] = mapped_column(Integer)
    month: Mapped[int] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(String(300))
    pack_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("salary_packs.id"), index=True)
    pack_version: Mapped[int] = mapped_column(Integer)
    city_class: Mapped[str] = mapped_column(String(10))
    # arrears: drawn = locked regular runs (or base_pack_id where none), due = pack_id
    base_pack_id: Mapped[uuid.UUID | None]
    period_from: Mapped[dt.date | None] = mapped_column(Date)
    period_to: Mapped[dt.date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft, checked, locked
    prepared_by: Mapped[uuid.UUID | None]
    checked_by: Mapped[uuid.UUID | None]
    checked_at: Mapped[dt.datetime | None]
    check_note: Mapped[str | None] = mapped_column(Text)
    locked_by: Mapped[uuid.UUID | None]
    locked_at: Mapped[dt.datetime | None]
    totals: Mapped[dict] = mapped_column(default=dict)
    remarks: Mapped[str | None] = mapped_column(Text)


class SalaryLine(Syncable, Base):
    """One employee's bill in a run: entered inputs, reasoned overrides and the stored result."""

    __tablename__ = "salary_lines"
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("salary_runs.id"), index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("employees.id"), index=True)
    inputs: Mapped[dict] = mapped_column(default=dict)
    # {head_key: {"value": "...", "reason": "...", "by": user_id, "at": iso}}
    overrides: Mapped[dict] = mapped_column(default=dict)
    # {"heads": {...}, "totals": {...}, "values": {...}, "errors": {...}, "master": {...}, ...}
    computed: Mapped[dict] = mapped_column(default=dict)
    calculation_trace: Mapped[list] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open, frozen (run checked/locked)
    remarks: Mapped[str | None] = mapped_column(Text)
