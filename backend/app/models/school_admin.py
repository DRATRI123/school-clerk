"""School administration: students, academic years, certificates, attendance, inward/outward."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import Boolean, Date, ForeignKey, Integer, String, Text, UniqueConstraint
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
