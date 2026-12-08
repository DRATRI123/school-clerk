"""Salary: pay-rule packs (configuration), monthly/arrear runs and their per-employee lines."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import Boolean, Date, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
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


class TaxPack(Syncable, Base):
    """Income-tax rules for one financial year (slabs per regime, standard deduction,
    rebate, surcharge, cess, deduction caps, HRA exemption rule). Pure data; approved
    packs are frozen and changes need a new version."""

    __tablename__ = "salary_tax_packs"
    key: Mapped[str] = mapped_column(String(63), index=True)
    pack_version: Mapped[int] = mapped_column(Integer, default=1)
    fy: Mapped[int] = mapped_column(Integer, index=True)  # financial year starting April of this year
    name_en: Mapped[str] = mapped_column(String(300))
    name_gu: Mapped[str | None] = mapped_column(String(300))
    definition: Mapped[dict] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft, approved, retired
    approved_by: Mapped[uuid.UUID | None]
    approved_at: Mapped[dt.datetime | None]
    approval_note: Mapped[str | None] = mapped_column(Text)


class TaxDeclaration(Syncable, Base):
    """An employee's annual income-tax declaration: regime, investments, rent, other income."""

    __tablename__ = "salary_tax_declarations"
    __table_args__ = (UniqueConstraint("workspace_id", "employee_id", "fy", name="uq_tax_declaration"),)
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("employees.id"), index=True)
    fy: Mapped[int] = mapped_column(Integer, index=True)
    regime: Mapped[str] = mapped_column(String(10), default="new")  # old, new
    metro: Mapped[bool] = mapped_column(Boolean, default=False)  # rented house in a metro city (HRA rule)
    rent_paid: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))  # for the year
    other_income: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))  # for the year
    other_income_note: Mapped[str | None] = mapped_column(Text)
    # {deduction_key: "amount"} for the year; keys are the tax pack's deductions
    investments: Mapped[dict] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft, verified
    verified_by: Mapped[uuid.UUID | None]
    verified_at: Mapped[dt.datetime | None]
    remarks: Mapped[str | None] = mapped_column(Text)
