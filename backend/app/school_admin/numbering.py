"""Server-assigned register numbers (certificates, inward/outward register).

An offline device can only give a *provisional* number: two devices that issue a
certificate while offline would both pick the next number they know of. The server
therefore assigns the number when the record arrives (``EntitySpec.assign_numbers``,
called by ``RecordService.create`` for API writes and sync pushes alike), ignoring the
number the client sent; the push result and the pull feed return the real one.

Concurrency: the school row is locked (``SELECT ... FOR UPDATE``) before the current
maximum is read, so on PostgreSQL two transactions numbering the same school's registers
wait for each other and the second one sees the first one's number. SQLite has no row
locks (it serialises writers per database); there ``RecordService.create`` relies on its
retry loop: a clash on the unique constraint rolls back a savepoint and takes the next
number. Deleted rows count too: a number is never reused.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import func, select

from app.models import AcademicYear, Correspondence, School, Student, StudentCertificate

from .certificates import KIND_PREFIX, academic_year_for, certificate_number


class NumberingError(ValueError):
    """Input that cannot be numbered; reported to the client as an invalid value."""


def _uuid(v, what: str) -> uuid.UUID:
    if isinstance(v, uuid.UUID):
        return v
    try:
        return uuid.UUID(str(v))
    except (TypeError, ValueError) as exc:
        raise NumberingError(f"{what} is required") from exc


def lock_register(session, school_id) -> None:
    """Serialise number assignment per school until the transaction ends."""
    session.execute(select(School.id).where(School.id == school_id).with_for_update())


def current_max(session, column, *where) -> int:
    """Highest number used so far (deleted rows included), 0 when none."""
    return session.scalar(select(func.max(column)).where(*where)) or 0


def year_label(session, school_id, on: dt.date) -> str:
    """Academic year containing ``on`` from the school's master; otherwise June-May."""
    stmt = select(AcademicYear.label).where(
        AcademicYear.school_id == school_id,
        AcademicYear.start_date <= on,
        AcademicYear.end_date >= on,
        AcademicYear.deleted_at.is_(None),
    )
    label = session.scalars(stmt.order_by(AcademicYear.start_date.desc())).first()
    return label or academic_year_for(on)


def _as_date(v) -> dt.date:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, str) and v:
        return dt.date.fromisoformat(v[:10])
    return dt.date.today()


def number_certificate(svc, clean: dict) -> None:
    """Assign serial_number / copy_number / certificate_number and the academic year."""
    s = svc.s
    C = StudentCertificate
    if clean.get("is_duplicate"):
        orig = s.get(C, _uuid(clean.get("original_id"), "original_id"))
        if orig is None or orig.is_duplicate:
            raise NumberingError("A duplicate needs original_id pointing to the original certificate")
        lock_register(s, orig.school_id)
        copies = current_max(
            s,
            C.copy_number,
            C.school_id == orig.school_id,
            C.kind == orig.kind,
            C.academic_year == orig.academic_year,
            C.serial_number == orig.serial_number,
        )
        clean.update(
            school_id=orig.school_id,
            student_id=orig.student_id,
            kind=orig.kind,
            academic_year=orig.academic_year,
            serial_number=orig.serial_number,
            certificate_number=orig.certificate_number,
            copy_number=copies + 1,
        )
        return
    kind = clean.get("kind")
    if kind not in KIND_PREFIX:
        raise NumberingError(f"kind must be one of {', '.join(KIND_PREFIX)}")
    student = s.get(Student, _uuid(clean.get("student_id"), "student_id"))
    if student is None or student.deleted_at is not None:
        raise NumberingError("student_id must be an existing student")
    school_id = student.school_id  # numbered in the student's own school register
    issue_date = _as_date(clean.get("issue_date"))
    lock_register(s, school_id)
    if kind == "lc":
        existing = s.scalars(
            select(C.certificate_number).where(
                C.student_id == student.id, C.kind == "lc", C.is_duplicate.is_(False), C.deleted_at.is_(None)
            )
        ).first()
        if existing is not None:
            raise NumberingError(f"A leaving certificate ({existing}) was already issued; issue a duplicate instead")
    year = year_label(s, school_id, issue_date)
    serial = current_max(s, C.serial_number, C.school_id == school_id, C.kind == kind, C.academic_year == year) + 1
    clean.update(
        school_id=school_id,
        issue_date=issue_date,
        academic_year=year,
        serial_number=serial,
        copy_number=0,
        is_duplicate=False,
        original_id=None,
        certificate_number=certificate_number(kind, year, serial),
    )


def number_correspondence(svc, clean: dict) -> None:
    """Assign register_year (from the entry date) and the next serial number."""
    s = svc.s
    direction = clean.get("direction")
    if direction not in ("inward", "outward"):
        raise NumberingError("direction must be inward or outward")
    school_id = _uuid(clean.get("school_id"), "school_id")
    if not clean.get("entry_date"):
        raise NumberingError("entry_date is required")
    year = _as_date(clean["entry_date"]).year
    lock_register(s, school_id)
    C = Correspondence
    serial = current_max(
        s, C.serial_number, C.school_id == school_id, C.direction == direction, C.register_year == year
    )
    clean.update(school_id=school_id, register_year=year, serial_number=serial + 1)
