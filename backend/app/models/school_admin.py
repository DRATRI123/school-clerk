"""School administration: students, academic years, enrolment history and promotion, certificates,
attendance, inward/outward, stock, library, grant and inspection registers."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import Boolean, Date, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.crypto import EncryptedString
from app.core.db import Base
from app.models.domain import Syncable


class AcademicYear(Syncable, Base):
    """Academic year of one school (e.g. 2026-27, June to May)."""

    __tablename__ = "academic_years"
    __table_args__ = (UniqueConstraint("workspace_id", "school_id", "label", name="uq_academic_year"),)
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    label: Mapped[str] = mapped_column(String(20))
    start_date: Mapped[dt.date] = mapped_column(Date)
    end_date: Mapped[dt.date] = mapped_column(Date)
    is_current: Mapped[bool] = mapped_column(Boolean, default=False)


class Student(Syncable, Base):
    """Student master; one row per entry in the school's General Register (GR)."""

    __tablename__ = "students"
    __table_args__ = (UniqueConstraint("workspace_id", "school_id", "gr_number", name="uq_student_gr"),)

    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    gr_number: Mapped[str] = mapped_column(String(30))
    # names
    name_en: Mapped[str] = mapped_column(String(200), index=True)
    name_gu: Mapped[str | None] = mapped_column(String(200), index=True)
    surname: Mapped[str | None] = mapped_column(String(100))
    father_name: Mapped[str | None] = mapped_column(String(200))
    mother_name: Mapped[str | None] = mapped_column(String(200))
    guardian_name: Mapped[str | None] = mapped_column(String(200))
    guardian_relation: Mapped[str | None] = mapped_column(String(50))
    guardian_occupation: Mapped[str | None] = mapped_column(String(100))
    # personal
    date_of_birth: Mapped[dt.date | None] = mapped_column(Date)
    birth_place: Mapped[str | None] = mapped_column(String(200))
    gender: Mapped[str | None] = mapped_column(String(20))
    caste_category: Mapped[str | None] = mapped_column(String(20))  # GEN, SEBC/OBC, SC, ST, EWS
    caste: Mapped[str | None] = mapped_column(String(100))
    religion: Mapped[str | None] = mapped_column(String(50))
    nationality: Mapped[str | None] = mapped_column(String(50))
    mother_tongue: Mapped[str | None] = mapped_column(String(50))
    aadhaar: Mapped[str | None] = mapped_column(EncryptedString(255))  # encrypted at rest
    udise_student_id: Mapped[str | None] = mapped_column(String(30))  # UDISE+ PEN / child UID
    # school record
    admission_date: Mapped[dt.date | None] = mapped_column(Date)
    admission_standard: Mapped[str | None] = mapped_column(String(20))
    current_standard: Mapped[str | None] = mapped_column(String(20), index=True)
    division: Mapped[str | None] = mapped_column(String(10))
    roll_number: Mapped[int | None]
    previous_school: Mapped[str | None] = mapped_column(String(300))
    address: Mapped[str | None] = mapped_column(Text)
    mobile: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="studying")  # studying, left, passed
    left_date: Mapped[dt.date | None] = mapped_column(Date)
    remarks: Mapped[str | None] = mapped_column(Text)
    custom: Mapped[dict] = mapped_column(default=dict)


class StudentCertificate(Syncable, Base):
    """An issued leaving / bonafide / character certificate. Frozen once issued:
    ``snapshot`` holds the student and school data exactly as printed."""

    __tablename__ = "student_certificates"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "school_id",
            "kind",
            "academic_year",
            "serial_number",
            "copy_number",
            name="uq_certificate_serial",
        ),
    )
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id"), index=True)
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # lc, bonafide, character
    academic_year: Mapped[str] = mapped_column(String(20))
    serial_number: Mapped[int] = mapped_column(Integer)
    copy_number: Mapped[int] = mapped_column(Integer, default=0)  # 0 = original, 1.. = duplicates
    certificate_number: Mapped[str] = mapped_column(String(60))
    issue_date: Mapped[dt.date] = mapped_column(Date)
    # LC details
    leaving_date: Mapped[dt.date | None] = mapped_column(Date)
    leaving_reason: Mapped[str | None] = mapped_column(Text)
    standard_studying: Mapped[str | None] = mapped_column(String(40))
    progress: Mapped[str | None] = mapped_column(String(100))
    conduct: Mapped[str | None] = mapped_column(String(100))
    purpose: Mapped[str | None] = mapped_column(Text)  # bonafide: why it is needed
    remarks: Mapped[str | None] = mapped_column(Text)
    # duplicates
    is_duplicate: Mapped[bool] = mapped_column(Boolean, default=False)
    original_id: Mapped[uuid.UUID | None]
    duplicate_reason: Mapped[str | None] = mapped_column(Text)
    snapshot: Mapped[dict] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(20), default="issued")
    issued_by: Mapped[uuid.UUID | None]


class AttendanceDay(Syncable, Base):
    """Daily attendance of one standard/division: ``marks`` maps student id -> P / A."""

    __tablename__ = "attendance_days"
    __table_args__ = (
        UniqueConstraint("workspace_id", "school_id", "on_date", "standard", "division", name="uq_attendance_day"),
    )
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    on_date: Mapped[dt.date] = mapped_column(Date, index=True)
    standard: Mapped[str] = mapped_column(String(20))
    division: Mapped[str] = mapped_column(String(10), default="")
    marks: Mapped[dict] = mapped_column(default=dict)
    holiday: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str | None] = mapped_column(Text)


class Correspondence(Syncable, Base):
    """Inward / outward register entry, numbered per school, direction and year."""

    __tablename__ = "correspondence"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id", "school_id", "direction", "register_year", "serial_number", name="uq_correspondence_serial"
        ),
    )
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    direction: Mapped[str] = mapped_column(String(10))  # inward, outward
    register_year: Mapped[int] = mapped_column(Integer)
    serial_number: Mapped[int] = mapped_column(Integer)
    entry_date: Mapped[dt.date] = mapped_column(Date, index=True)
    party: Mapped[str] = mapped_column(String(300))  # received from / sent to
    subject: Mapped[str] = mapped_column(Text)
    reference_number: Mapped[str | None] = mapped_column(String(100))
    reference_date: Mapped[dt.date | None] = mapped_column(Date)
    file_number: Mapped[str | None] = mapped_column(String(100))
    mode: Mapped[str | None] = mapped_column(String(30))  # post, hand, email, ...
    remarks: Mapped[str | None] = mapped_column(Text)
    attachment_file_ids: Mapped[list] = mapped_column(default=list)


class StudentEnrolment(Syncable, Base):
    """Class membership of a student in one academic year (history for the registers).

    ``result`` is the year-end outcome: promoted, detained, left, passed (completed the
    school's last standard), or empty while the year is running."""

    __tablename__ = "student_enrolments"
    __table_args__ = (
        UniqueConstraint("workspace_id", "school_id", "student_id", "academic_year", name="uq_student_enrolment"),
    )
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id"), index=True)
    academic_year: Mapped[str] = mapped_column(String(20), index=True)
    standard: Mapped[str] = mapped_column(String(20))
    division: Mapped[str] = mapped_column(String(10), default="")
    roll_number: Mapped[int | None]
    result: Mapped[str | None] = mapped_column(String(20))
    promotion_batch_id: Mapped[uuid.UUID | None]
    remarks: Mapped[str | None] = mapped_column(Text)


class PromotionBatch(Syncable, Base):
    """One year-end promotion of a standard/division, applied in a single audited step."""

    __tablename__ = "promotion_batches"
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    from_year: Mapped[str] = mapped_column(String(20))
    to_year: Mapped[str] = mapped_column(String(20))
    standard: Mapped[str] = mapped_column(String(20))
    division: Mapped[str] = mapped_column(String(10), default="")
    to_standard: Mapped[str | None] = mapped_column(String(20))
    to_division: Mapped[str] = mapped_column(String(10), default="")
    counts: Mapped[dict] = mapped_column(default=dict)  # result -> number of students
    status: Mapped[str] = mapped_column(String(20), default="applied")
    applied_by: Mapped[uuid.UUID | None]
    applied_on: Mapped[dt.date | None] = mapped_column(Date)


# ------------------------------------------------------------------ stock register
class StockItem(Syncable, Base):
    """An article in the dead-stock (furniture, equipment) or consumable stock register."""

    __tablename__ = "stock_items"
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    name_en: Mapped[str] = mapped_column(String(200))
    name_gu: Mapped[str | None] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(20), default="consumable")  # dead_stock, consumable
    unit: Mapped[str] = mapped_column(String(30))
    remarks: Mapped[str | None] = mapped_column(Text)


class StockEntry(Syncable, Base):
    """A receipt into or an issue out of stock; the balance is the running sum by date."""

    __tablename__ = "stock_entries"
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stock_items.id"), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # receipt, issue
    entry_date: Mapped[dt.date] = mapped_column(Date, index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    rate: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    voucher_number: Mapped[str | None] = mapped_column(String(100))  # bill no. / issue voucher no.
    party: Mapped[str | None] = mapped_column(String(300))  # supplier or issued to
    remarks: Mapped[str | None] = mapped_column(Text)


class StockVerification(Syncable, Base):
    """Yearly physical verification of one stock item."""

    __tablename__ = "stock_verifications"
    __table_args__ = (
        UniqueConstraint("workspace_id", "school_id", "item_id", "academic_year", name="uq_stock_verification"),
    )
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stock_items.id"), index=True)
    academic_year: Mapped[str] = mapped_column(String(20))
    verified_on: Mapped[dt.date] = mapped_column(Date)
    book_balance: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    physical_quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    verified_by_name: Mapped[str | None] = mapped_column(String(200))
    remarks: Mapped[str | None] = mapped_column(Text)


# ---------------------------------------------------------------- library register
class LibraryBook(Syncable, Base):
    """A book in the library accession register; accession number unique per school."""

    __tablename__ = "library_books"
    __table_args__ = (UniqueConstraint("workspace_id", "school_id", "accession_number", name="uq_library_accession"),)
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    accession_number: Mapped[str] = mapped_column(String(30))
    accession_date: Mapped[dt.date | None] = mapped_column(Date)
    title_en: Mapped[str | None] = mapped_column(String(300), index=True)
    title_gu: Mapped[str | None] = mapped_column(String(300), index=True)
    author: Mapped[str | None] = mapped_column(String(300))
    publisher: Mapped[str | None] = mapped_column(String(300))
    publication_year: Mapped[int | None] = mapped_column(Integer)
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    isbn: Mapped[str | None] = mapped_column(String(20))
    category: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="available")  # available, issued, lost, withdrawn
    remarks: Mapped[str | None] = mapped_column(Text)


class LibraryLoan(Syncable, Base):
    """A book issued to a student or a staff member."""

    __tablename__ = "library_loans"
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    book_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("library_books.id"), index=True)
    borrower_type: Mapped[str] = mapped_column(String(10))  # student, staff
    student_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("students.id"), index=True)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("employees.id"), index=True)
    borrower_name: Mapped[str] = mapped_column(String(200))
    issue_date: Mapped[dt.date] = mapped_column(Date, index=True)
    due_date: Mapped[dt.date] = mapped_column(Date, index=True)
    return_date: Mapped[dt.date | None] = mapped_column(Date)
    remarks: Mapped[str | None] = mapped_column(Text)


# ------------------------------------------------------------------ grant register
class Grant(Syncable, Base):
    """A grant received by the school under a scheme, with its sanction order."""

    __tablename__ = "grants"
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    scheme: Mapped[str] = mapped_column(String(300))
    financial_year: Mapped[str | None] = mapped_column(String(20))
    sanction_order_number: Mapped[str] = mapped_column(String(100))
    sanction_date: Mapped[dt.date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    received_date: Mapped[dt.date | None] = mapped_column(Date)
    purpose: Mapped[str | None] = mapped_column(Text)
    remarks: Mapped[str | None] = mapped_column(Text)


class GrantExpense(Syncable, Base):
    """Expenditure against a grant; ``override_reason`` is set when it exceeds the grant."""

    __tablename__ = "grant_expenses"
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    grant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("grants.id"), index=True)
    expense_date: Mapped[dt.date] = mapped_column(Date, index=True)
    voucher_number: Mapped[str] = mapped_column(String(100))
    particulars: Mapped[str] = mapped_column(Text)
    payee: Mapped[str | None] = mapped_column(String(300))
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    over_grant: Mapped[bool] = mapped_column(Boolean, default=False)
    override_reason: Mapped[str | None] = mapped_column(Text)


# ------------------------------------------------------------- inspection register
class Inspection(Syncable, Base):
    """An inspection visit by an officer."""

    __tablename__ = "inspections"
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    visit_date: Mapped[dt.date] = mapped_column(Date, index=True)
    officer_name: Mapped[str] = mapped_column(String(200))
    designation: Mapped[str | None] = mapped_column(String(200))
    purpose: Mapped[str | None] = mapped_column(String(300))
    remarks: Mapped[str | None] = mapped_column(Text)


class InspectionPoint(Syncable, Base):
    """A compliance point raised during an inspection."""

    __tablename__ = "inspection_points"
    school_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("schools.id"), index=True)
    inspection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("inspections.id"), index=True)
    serial: Mapped[int] = mapped_column(Integer)
    point: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open, in_progress, complied
    action_taken: Mapped[str | None] = mapped_column(Text)
    compliance_date: Mapped[dt.date | None] = mapped_column(Date)
