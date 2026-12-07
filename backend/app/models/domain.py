"""Workspace data: schools, employees, service book, forms, formulas, documents.

Every synchronisable table uses :class:`Syncable`: client-generated UUID
primary keys (so offline devices can create records), a server-assigned
``version``, and ``deleted_at`` tombstones instead of hard deletes.
"""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import Date, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from app.core.crypto import EncryptedString
from app.core.db import Base, WorkspaceScoped, utcnow


class Syncable(WorkspaceScoped):
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(default=utcnow)

    @declared_attr
    def updated_by(cls) -> Mapped[uuid.UUID | None]:
        return mapped_column(nullable=True)

    @declared_attr
    def deleted_at(cls) -> Mapped[dt.datetime | None]:
        return mapped_column(nullable=True, index=True)


class School(Syncable, Base):
    __tablename__ = "schools"
    name_en: Mapped[str] = mapped_column(String(300))
    name_gu: Mapped[str | None] = mapped_column(String(300))
    udise_code: Mapped[str | None] = mapped_column(String(20), index=True)
    index_number: Mapped[str | None] = mapped_column(String(30))
    address: Mapped[str | None] = mapped_column(Text)
    district: Mapped[str | None] = mapped_column(String(100))
    taluka: Mapped[str | None] = mapped_column(String(100))
    management_name: Mapped[str | None] = mapped_column(String(300))
    headmaster_name: Mapped[str | None] = mapped_column(String(200))
    custom: Mapped[dict] = mapped_column(default=dict)


class Employee(Syncable, Base):
    __tablename__ = "employees"
    __table_args__ = (UniqueConstraint("workspace_id", "employee_code", name="uq_employee_code"),)

    school_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("schools.id"), index=True)
    employee_code: Mapped[str | None] = mapped_column(String(50))
    # personal
    name_en: Mapped[str] = mapped_column(String(200), index=True)
    name_gu: Mapped[str | None] = mapped_column(String(200), index=True)
    father_name: Mapped[str | None] = mapped_column(String(200))
    mother_name: Mapped[str | None] = mapped_column(String(200))
    date_of_birth: Mapped[dt.date | None] = mapped_column(Date)
    gender: Mapped[str | None] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(Text)
    mobile: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(254))
    emergency_contact: Mapped[str | None] = mapped_column(String(200))
    photo_file_id: Mapped[uuid.UUID | None]
    # employment
    appointment_date: Mapped[dt.date | None] = mapped_column(Date)
    joining_date: Mapped[dt.date | None] = mapped_column(Date)
    designation: Mapped[str | None] = mapped_column(String(100))
    department: Mapped[str | None] = mapped_column(String(100))
    subject: Mapped[str | None] = mapped_column(String(100))
    employment_category: Mapped[str | None] = mapped_column(String(50))
    employment_type: Mapped[str | None] = mapped_column(String(50))
    appointment_order_number: Mapped[str | None] = mapped_column(String(100))
    confirmation_date: Mapped[dt.date | None] = mapped_column(Date)
    probation_end_date: Mapped[dt.date | None] = mapped_column(Date)
    seniority_number: Mapped[int | None]
    retirement_date: Mapped[dt.date | None] = mapped_column(Date)
    # financial
    basic_pay: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    pay_level: Mapped[str | None] = mapped_column(String(20))
    grade_pay: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    pension_scheme: Mapped[str | None] = mapped_column(String(30))  # e.g. GPF/OPS, NPS
    gpf_number: Mapped[str | None] = mapped_column(String(50))
    pran: Mapped[str | None] = mapped_column(String(20))
    bank_name: Mapped[str | None] = mapped_column(String(200))
    bank_ifsc: Mapped[str | None] = mapped_column(String(15))
    # sensitive: encrypted at rest
    aadhaar: Mapped[str | None] = mapped_column(EncryptedString(255))
    pan: Mapped[str | None] = mapped_column(EncryptedString(255))
    bank_account_number: Mapped[str | None] = mapped_column(EncryptedString(255))
    # unlimited tenant-defined fields (validated against custom field definitions)
    custom: Mapped[dict] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(20), default="active")


class ServiceEvent(Syncable, Base):
    """One chronological service book entry."""

    __tablename__ = "service_events"
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("employees.id"), index=True)
    event_type: Mapped[str] = mapped_column(String(40))  # appointment, promotion, increment, ...
    effective_date: Mapped[dt.date] = mapped_column(Date, index=True)
    end_date: Mapped[dt.date | None] = mapped_column(Date)
    order_number: Mapped[str | None] = mapped_column(String(100))
    order_date: Mapped[dt.date | None] = mapped_column(Date)
    issuing_authority: Mapped[str | None] = mapped_column(String(200))
    remarks: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(default=dict)  # pay before/after, from/to school, leave type...
    attachment_file_ids: Mapped[list] = mapped_column(default=list)
    entered_by: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft, submitted, approved
    approved_by: Mapped[uuid.UUID | None]
    approved_at: Mapped[dt.datetime | None]


class CustomFieldDefinition(Syncable, Base):
    """Tenant-defined extra fields on master entities (employee.custom.<key>)."""

    __tablename__ = "custom_field_definitions"
    __table_args__ = (UniqueConstraint("workspace_id", "entity", "key", name="uq_custom_field"),)
    entity: Mapped[str] = mapped_column(String(30))
    key: Mapped[str] = mapped_column(String(63))
    definition: Mapped[dict] = mapped_column(default=dict)  # a FieldDef JSON


class FormDefinition(Syncable, Base):
    __tablename__ = "form_definitions"
    key: Mapped[str] = mapped_column(String(63), index=True)
    title_en: Mapped[str] = mapped_column(String(300))
    title_gu: Mapped[str | None] = mapped_column(String(300))
    form_version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft, published, archived
    definition: Mapped[dict] = mapped_column(default=dict)


class FormSubmission(Syncable, Base):
    __tablename__ = "form_submissions"
    form_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("form_definitions.id"), index=True)
    form_version: Mapped[int] = mapped_column(Integer)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("employees.id"), index=True)
    school_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("schools.id"), index=True)
    values: Mapped[dict] = mapped_column(default=dict)
    computed: Mapped[dict] = mapped_column(default=dict)
    calculation_trace: Mapped[list] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(20), default="draft")


class FormulaDefinition(Syncable, Base):
    """Named, versioned formula with an effective-date window (e.g. DA rate changes)."""

    __tablename__ = "formula_definitions"
    key: Mapped[str] = mapped_column(String(63), index=True)
    expression: Mapped[str] = mapped_column(Text)
    effective_from: Mapped[dt.date] = mapped_column(Date)
    effective_to: Mapped[dt.date | None] = mapped_column(Date)
    description_en: Mapped[str | None] = mapped_column(Text)
    description_gu: Mapped[str | None] = mapped_column(Text)
    reference: Mapped[str | None] = mapped_column(String(300))  # GR / circular number
    status: Mapped[str] = mapped_column(String(20), default="active")


class DocumentTemplate(Syncable, Base):
    __tablename__ = "document_templates"
    name_en: Mapped[str] = mapped_column(String(300))
    name_gu: Mapped[str | None] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(10))  # docx, html, xlsx
    file_key: Mapped[str | None] = mapped_column(String(300))  # storage key for docx
    html: Mapped[str | None] = mapped_column(Text)  # for html → pdf templates
    page: Mapped[dict] = mapped_column(default=dict)  # size, orientation, margins
    entity: Mapped[str | None] = mapped_column(String(30))


class GeneratedDocument(WorkspaceScoped, Base):
    """Immutable snapshot of an issued document: the data used and the file hash."""

    __tablename__ = "generated_documents"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    template_id: Mapped[uuid.UUID | None]
    template_version: Mapped[int | None]
    employee_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    format: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(300))
    data_snapshot: Mapped[dict] = mapped_column(default=dict)
    file_key: Mapped[str] = mapped_column(String(300))
    sha256: Mapped[str] = mapped_column(String(64))
    document_number: Mapped[str | None] = mapped_column(String(100), index=True)
    created_by: Mapped[uuid.UUID | None]
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
