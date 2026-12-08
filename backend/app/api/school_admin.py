"""School administration (Part 15): student master, General Register, leaving / bonafide /
character certificates, year-end promotion with class history (enrolments), daily attendance
with the monthly register, inward/outward register. Stock, library, grant and inspection
registers are in ``school_registers``."""

from __future__ import annotations

import calendar
import datetime as dt
import hashlib
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select

from app.core.storage import LocalStorage
from app.documents.docx_renderer import render_docx
from app.documents.pdf_renderer import html_to_pdf, render_html, render_pdf
from app.documents.xlsx_renderer import render_xlsx
from app.models import (
    AcademicYear,
    AttendanceDay,
    Correspondence,
    PromotionBatch,
    Student,
    StudentCertificate,
    StudentEnrolment,
)
from app.school_admin.certificates import (
    LAYOUTS,
    academic_year_for,
    certificate_number,
    gr_sort_key,
    template_context,
    words,
)
from app.sync.registry import ENTITIES, protect, serialize
from app.sync.service import Forbidden, ServiceError

from .deps import WorkspaceContext, workspace_context

router = APIRouter(prefix="/school", tags=["school administration"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
NOTICE_EN = "Certificates are printed from the General Register entries; verify the details before signing."
NOTICE_GU = "પ્રમાણપત્ર જનરલ રજીસ્ટરની નોંધ પરથી છપાય છે; સહી કરતાં પહેલાં વિગતો ચકાસો."
STATUSES = "^(studying|left|passed)$"


def _school(ctx: WorkspaceContext, school_id) -> dict:
    """The school must exist and be within the member's school scope."""
    svc = ctx.records
    school = svc.get("school", school_id)
    if ctx.actor.school_ids is not None and str(school.id) not in {str(x) for x in ctx.actor.school_ids}:
        raise Forbidden("Not permitted for this school")
    return svc.to_dict("school", school)


# ------------------------------------------------------------ academic years
class YearIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    school_id: uuid.UUID
    label: str = Field(pattern=r"^\d{4}-\d{2}$")
    start_date: dt.date
    end_date: dt.date
    is_current: bool = False


class YearPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str | None = Field(None, pattern=r"^\d{4}-\d{2}$")
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    is_current: bool | None = None


def _unset_current(ctx: WorkspaceContext, school_id, keep_id) -> None:
    svc = ctx.records
    stmt = svc.query("academic_year").where(
        AcademicYear.school_id == school_id, AcademicYear.is_current.is_(True), AcademicYear.id != keep_id
    )
    for y in ctx.db.scalars(stmt).all():
        svc.update("academic_year", y.id, {"is_current": False})


@router.get("/academic-years")
def list_years(school_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    rows = ctx.db.scalars(
        svc.query("academic_year").where(AcademicYear.school_id == school_id).order_by(AcademicYear.start_date.desc())
    )
    return [svc.to_dict("academic_year", y) for y in rows]


@router.post("/academic-years", status_code=201)
def create_year(body: YearIn, ctx: WorkspaceContext = Depends(workspace_context)):
    _school(ctx, body.school_id)
    if body.end_date <= body.start_date:
        raise ServiceError("End date must be after the start date", code="invalid_dates")
    y = ctx.records.create("academic_year", body.model_dump(mode="json"))
    if body.is_current:
        _unset_current(ctx, y.school_id, y.id)
    ctx.commit()
    return ctx.records.to_dict("academic_year", y)


@router.patch("/academic-years/{year_id}")
def update_year(year_id: uuid.UUID, body: YearPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    y = ctx.records.update("academic_year", year_id, body.model_dump(mode="json", exclude_unset=True))
    if y.end_date <= y.start_date:
        raise ServiceError("End date must be after the start date", code="invalid_dates")
    if body.is_current:
        _unset_current(ctx, y.school_id, y.id)
    ctx.commit()
    return ctx.records.to_dict("academic_year", y)


def year_label(ctx: WorkspaceContext, school_id, on: dt.date) -> str:
    """Academic year containing ``on`` from the school's master; otherwise June-May."""
    stmt = ctx.records.query("academic_year").where(
        AcademicYear.school_id == school_id, AcademicYear.start_date <= on, AcademicYear.end_date >= on
    )
    y = ctx.db.scalars(stmt.order_by(AcademicYear.start_date.desc())).first()
    return y.label if y else academic_year_for(on)


# ------------------------------------------------------------------ students
class StudentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    school_id: uuid.UUID | None = None
    gr_number: str | None = Field(None, min_length=1, max_length=30)
    name_en: str | None = Field(None, min_length=1, max_length=200)
    name_gu: str | None = Field(None, max_length=200)
    surname: str | None = Field(None, max_length=100)
    father_name: str | None = Field(None, max_length=200)
    mother_name: str | None = Field(None, max_length=200)
    guardian_name: str | None = Field(None, max_length=200)
    guardian_relation: str | None = Field(None, max_length=50)
    guardian_occupation: str | None = Field(None, max_length=100)
    date_of_birth: dt.date | None = None
    birth_place: str | None = Field(None, max_length=200)
    gender: str | None = Field(None, pattern="^(male|female|other)$")
    caste_category: str | None = Field(None, max_length=20)
    caste: str | None = Field(None, max_length=100)
    religion: str | None = Field(None, max_length=50)
    nationality: str | None = Field(None, max_length=50)
    mother_tongue: str | None = Field(None, max_length=50)
    aadhaar: str | None = Field(None, pattern=r"^\d{12}$")
    udise_student_id: str | None = Field(None, max_length=30)
    admission_date: dt.date | None = None
    admission_standard: str | None = Field(None, max_length=20)
    current_standard: str | None = Field(None, max_length=20)
    division: str | None = Field(None, max_length=10)
    roll_number: int | None = Field(None, ge=0, le=100000)
    previous_school: str | None = Field(None, max_length=300)
    address: str | None = Field(None, max_length=2000)
    mobile: str | None = Field(None, pattern=r"^[0-9+\- ]{6,20}$")
    status: str | None = Field(None, pattern=STATUSES)
    left_date: dt.date | None = None
    remarks: str | None = Field(None, max_length=4000)
    custom: dict | None = None


class StudentCreate(StudentIn):
    id: uuid.UUID | None = None  # client-generated ids (offline-first)
    school_id: uuid.UUID
    gr_number: str = Field(min_length=1, max_length=30)
    name_en: str = Field(min_length=1, max_length=200)


class StudentPatch(StudentIn):
    expected_version: int | None = None


def student_view(ctx: WorkspaceContext, s: Student) -> dict:
    d = ctx.records.to_dict("student", s)
    w = words(s.date_of_birth) if s.date_of_birth else {"en": "", "gu": ""}
    d["date_of_birth_words_en"], d["date_of_birth_words_gu"] = w["en"], w["gu"]
    return d


def _student_fields(body: StudentIn, *, exclude_unset: bool) -> dict:
    fields = body.model_dump(mode="json", exclude_unset=exclude_unset, exclude={"id", "expected_version"})
    if fields.get("gr_number"):
        fields["gr_number"] = fields["gr_number"].strip()
    if not exclude_unset:
        fields = {k: v for k, v in fields.items() if v is not None}
    return fields


@router.get("/students")
def list_students(
    ctx: WorkspaceContext = Depends(workspace_context),
    school_id: uuid.UUID | None = None,
    q: str | None = Query(None, max_length=100),
    standard: str | None = Query(None, max_length=20),
    division: str | None = Query(None, max_length=10),
    status: str | None = Query(None, pattern=STATUSES),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    svc = ctx.records
    stmt = svc.query("student")
    if school_id:
        stmt = stmt.where(Student.school_id == school_id)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(
            or_(
                Student.name_en.ilike(like),
                Student.name_gu.ilike(like),
                Student.gr_number == q.strip(),
                Student.father_name.ilike(like),
                Student.surname.ilike(like),
            )
        )
    if standard:
        stmt = stmt.where(Student.current_standard == standard)
    if division:
        stmt = stmt.where(Student.division == division)
    if status:
        stmt = stmt.where(Student.status == status)
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = ctx.db.scalars(
        stmt.order_by(Student.current_standard, Student.division, Student.roll_number, Student.name_en)
        .limit(limit)
        .offset(offset)
    ).all()
    return {"total": total, "items": [student_view(ctx, s) for s in rows]}


@router.post("/students", status_code=201)
def create_student(body: StudentCreate, ctx: WorkspaceContext = Depends(workspace_context)):
    _school(ctx, body.school_id)
    fields = _student_fields(body, exclude_unset=False)
    fields.setdefault("status", "studying")
    s = ctx.records.create("student", fields, record_id=body.id)
    ctx.commit()
    return student_view(ctx, s)


@router.get("/students/{student_id}")
def get_student(student_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    s = svc.get("student", student_id)
    certs = ctx.db.scalars(
        svc.query("student_certificate")
        .where(StudentCertificate.student_id == s.id)
        .order_by(StudentCertificate.issue_date.desc(), StudentCertificate.created_at.desc())
    ).all()
    enrolments = ctx.db.scalars(
        svc.query("student_enrolment")
        .where(StudentEnrolment.student_id == s.id)
        .order_by(StudentEnrolment.academic_year.desc())
    ).all()
    return {
        "student": student_view(ctx, s),
        "school": _school(ctx, s.school_id),
        "certificates": [_cert_view(ctx, c, with_snapshot=False) for c in certs],
        "enrolments": [svc.to_dict("student_enrolment", e) for e in enrolments],
    }


@router.patch("/students/{student_id}")
def update_student(student_id: uuid.UUID, body: StudentPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    fields = _student_fields(body, exclude_unset=True)
    for required in ("school_id", "gr_number", "name_en"):
        if required in fields and not fields[required]:
            raise ServiceError(f"{required} cannot be blank", code="invalid_value")
    s = ctx.records.update("student", student_id, fields, expected_version=body.expected_version)
    if {"current_standard", "division", "roll_number"} & set(fields):
        _sync_current_enrolment(ctx, s)
    ctx.commit()
    return student_view(ctx, s)


def _sync_current_enrolment(ctx: WorkspaceContext, s: Student) -> None:
    """A class correction also corrects the student's open enrolment row (the latest year,
    not yet closed by a promotion); closed years stay as history."""
    e = ctx.db.scalars(
        ctx.records.query("student_enrolment")
        .where(StudentEnrolment.student_id == s.id)
        .order_by(StudentEnrolment.academic_year.desc())
    ).first()
    if e is not None and e.result is None and s.current_standard:
        ctx.records.update(
            "student_enrolment",
            e.id,
            {"standard": s.current_standard, "division": s.division or "", "roll_number": s.roll_number},
        )


# --------------------------------------------------------- General Register
GR_COLUMNS = [
    ("gr_number", "G.R. No.", "જી.આર. નં.", "text"),
    ("admission_date", "Admission date", "પ્રવેશ તારીખ", "date"),
    ("name_en", "Name", "નામ (અંગ્રેજી)", "text"),
    ("name_gu", "Name (Gujarati)", "નામ", "text"),
    ("surname", "Surname", "અટક", "text"),
    ("father_name", "Father", "પિતાનું નામ", "text"),
    ("mother_name", "Mother", "માતાનું નામ", "text"),
    ("date_of_birth", "Date of birth", "જન્મ તારીખ", "date"),
    ("date_of_birth_words_gu", "Date of birth in words", "જન્મ તારીખ (શબ્દોમાં)", "text"),
    ("birth_place", "Birth place", "જન્મ સ્થળ", "text"),
    ("gender", "Gender", "જાતિ", "text"),
    ("religion", "Religion", "ધર્મ", "text"),
    ("caste", "Caste", "જ્ઞાતિ", "text"),
    ("caste_category", "Category", "કેટેગરી", "text"),
    ("udise_student_id", "UDISE student ID", "યુ-ડાયસ નં.", "text"),
    ("admission_standard", "Admitted in std.", "પ્રવેશ ધોરણ", "text"),
    ("previous_school", "Previous school", "અગાઉની શાળા", "text"),
    ("current_standard", "Current std.", "હાલનું ધોરણ", "text"),
    ("division", "Div.", "વર્ગ", "text"),
    ("status", "Status", "સ્થિતિ", "text"),
    ("left_date", "Leaving date", "શાળા છોડ્યા તારીખ", "date"),
    ("lc_number", "LC No.", "એલ.સી. નં.", "text"),
]


def _gr_rows(ctx: WorkspaceContext, school_id) -> list[dict]:
    svc = ctx.records
    students = ctx.db.scalars(svc.query("student").where(Student.school_id == school_id)).all()
    lcs = ctx.db.scalars(
        svc.query("student_certificate").where(
            StudentCertificate.school_id == school_id,
            StudentCertificate.kind == "lc",
            StudentCertificate.is_duplicate.is_(False),
        )
    ).all()
    lc_by_student = {c.student_id: c.certificate_number for c in lcs}
    rows = []
    for s in sorted(students, key=lambda s: gr_sort_key(s.gr_number)):
        d = student_view(ctx, s)
        d["lc_number"] = lc_by_student.get(s.id)
        rows.append(d)
    return rows


@router.get("/gr-register")
def gr_register(school_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    school = _school(ctx, school_id)
    return {"school": school, "rows": _gr_rows(ctx, school_id)}


@router.get("/gr-register/export")
def gr_register_export(
    school_id: uuid.UUID,
    lang: str = Query("gu", pattern="^(gu|en)$"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    school = _school(ctx, school_id)
    rows = _gr_rows(ctx, school_id)
    cols = [{"key": k, "label_en": en, "label_gu": gu, "type": t} for k, en, gu, t in GR_COLUMNS]
    name = school.get("name_gu") if lang == "gu" else school.get("name_en")
    title = f"{name or school['name_en']} — {'જનરલ રજીસ્ટર' if lang == 'gu' else 'General Register'}"
    content = render_xlsx(cols, rows, title=title, lang=lang, sheet_name="GR")
    ctx.records.audit("export.xlsx", "student", None, {"register": "gr", "rows": len(rows)})
    ctx.commit()
    return Response(
        content, media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="general-register.xlsx"'}
    )


# -------------------------------------------------------------- certificates
class CertificateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(pattern="^(lc|bonafide|character)$")
    issue_date: dt.date | None = None
    leaving_date: dt.date | None = None
    leaving_reason: str | None = Field(None, max_length=1000)
    standard_studying: str | None = Field(None, max_length=40)
    progress: str | None = Field(None, max_length=100)
    conduct: str | None = Field(None, max_length=100)
    purpose: str | None = Field(None, max_length=1000)
    remarks: str | None = Field(None, max_length=2000)


class DuplicateIn(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)
    issue_date: dt.date | None = None


def _cert_view(ctx: WorkspaceContext, c: StudentCertificate, *, with_snapshot: bool = True) -> dict:
    d = ctx.records.to_dict("student_certificate", c)
    if with_snapshot:
        ctxt = template_context(d, reveal_sensitive=ctx.actor.can("student.sensitive.read"))
        d["snapshot"] = {"student": ctxt["student"], "school": ctxt["school"]}
    else:
        d.pop("snapshot", None)
    d["notice_en"], d["notice_gu"] = NOTICE_EN, NOTICE_GU
    return d


def _next_serial(ctx: WorkspaceContext, school_id, kind: str, year: str) -> int:
    # deleted rows included: a serial number is never reused
    current = ctx.db.scalar(
        select(func.max(StudentCertificate.serial_number)).where(
            StudentCertificate.school_id == school_id,
            StudentCertificate.kind == kind,
            StudentCertificate.academic_year == year,
        )
    )
    return (current or 0) + 1


@router.post("/students/{student_id}/certificates", status_code=201)
def issue_certificate(student_id: uuid.UUID, body: CertificateIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("certificate.issue")
    svc = ctx.records
    s = svc.get("student", student_id)
    school = _school(ctx, s.school_id)
    issue_date = body.issue_date or dt.date.today()
    fields = body.model_dump(mode="json", exclude_unset=True)
    fields.pop("issue_date", None)
    if body.kind == "lc":
        existing = ctx.db.scalars(
            svc.query("student_certificate").where(
                StudentCertificate.student_id == s.id,
                StudentCertificate.kind == "lc",
                StudentCertificate.is_duplicate.is_(False),
            )
        ).first()
        if existing is not None:
            raise ServiceError(
                f"A leaving certificate ({existing.certificate_number}) was already issued; issue a duplicate instead",
                code="lc_already_issued",
                details={"certificate_id": str(existing.id)},
            )
        if not body.leaving_date or not body.leaving_reason:
            raise ServiceError("Leaving date and reason are required for a leaving certificate", code="invalid_value")
        if s.admission_date and body.leaving_date < s.admission_date:
            raise ServiceError("Leaving date is before the admission date", code="invalid_dates")
        if body.leaving_date > issue_date:
            raise ServiceError("Leaving date is after the issue date", code="invalid_dates")
    elif body.kind == "bonafide" and s.status != "studying":
        raise ServiceError("A bonafide certificate is only for a student who is studying", code="not_studying")
    fields.setdefault("standard_studying", " ".join(x for x in (s.current_standard, s.division) if x) or None)
    if body.kind == "character" and not fields.get("leaving_date") and s.left_date:
        fields["leaving_date"] = s.left_date.isoformat()

    year = year_label(ctx, s.school_id, issue_date)
    serial = _next_serial(ctx, s.school_id, body.kind, year)
    # the snapshot keeps the real Aadhaar (encrypted), even if the issuer may only see it masked
    snapshot = {"student": protect(ENTITIES["student"], serialize(ENTITIES["student"], s)), "school": school}
    cert = svc.create(
        "student_certificate",
        {
            **fields,
            "student_id": str(s.id),
            "school_id": str(s.school_id),
            "academic_year": year,
            "serial_number": serial,
            "copy_number": 0,
            "certificate_number": certificate_number(body.kind, year, serial),
            "issue_date": issue_date.isoformat(),
            "snapshot": snapshot,
            "status": "issued",
            "issued_by": str(ctx.user.id),
        },
    )
    if body.kind == "lc":
        svc.update("student", s.id, {"status": "left", "left_date": body.leaving_date.isoformat()})
    svc.audit(
        "certificate.issue", "student_certificate", cert.id, {"kind": body.kind, "number": cert.certificate_number}
    )
    ctx.commit()
    return _cert_view(ctx, cert)


@router.post("/certificates/{cert_id}/duplicate", status_code=201)
def duplicate_certificate(cert_id: uuid.UUID, body: DuplicateIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("certificate.issue")
    svc = ctx.records
    orig = svc.get("student_certificate", cert_id)
    if orig.is_duplicate:
        orig = svc.get("student_certificate", orig.original_id)
    copies = ctx.db.scalar(
        select(func.max(StudentCertificate.copy_number)).where(
            StudentCertificate.school_id == orig.school_id,
            StudentCertificate.kind == orig.kind,
            StudentCertificate.academic_year == orig.academic_year,
            StudentCertificate.serial_number == orig.serial_number,
        )
    )
    keep = (
        "student_id",
        "school_id",
        "kind",
        "academic_year",
        "serial_number",
        "certificate_number",
        "leaving_date",
        "leaving_reason",
        "standard_studying",
        "progress",
        "conduct",
        "purpose",
        "remarks",
        "snapshot",
    )
    data = {k: v for k, v in ctx.records.to_dict("student_certificate", orig).items() if k in keep}
    data["snapshot"] = orig.snapshot  # still encrypted
    dup = svc.create(
        "student_certificate",
        {
            **data,
            "copy_number": (copies or 0) + 1,
            "issue_date": (body.issue_date or dt.date.today()).isoformat(),
            "is_duplicate": True,
            "original_id": str(orig.id),
            "duplicate_reason": body.reason,
            "status": "issued",
            "issued_by": str(ctx.user.id),
        },
    )
    svc.audit("certificate.duplicate", "student_certificate", dup.id, {"original_id": str(orig.id)})
    ctx.commit()
    return _cert_view(ctx, dup)


@router.get("/certificates")
def list_certificates(
    ctx: WorkspaceContext = Depends(workspace_context),
    school_id: uuid.UUID | None = None,
    kind: str | None = Query(None, pattern="^(lc|bonafide|character)$"),
    academic_year: str | None = Query(None, max_length=20),
    limit: int = Query(100, ge=1, le=1000),
):
    svc = ctx.records
    stmt = svc.query("student_certificate")
    if school_id:
        stmt = stmt.where(StudentCertificate.school_id == school_id)
    if kind:
        stmt = stmt.where(StudentCertificate.kind == kind)
    if academic_year:
        stmt = stmt.where(StudentCertificate.academic_year == academic_year)
    rows = ctx.db.scalars(
        stmt.order_by(
            StudentCertificate.academic_year.desc(),
            StudentCertificate.serial_number.desc(),
            StudentCertificate.copy_number.desc(),
        ).limit(limit)
    ).all()
    out = []
    for c in rows:
        d = _cert_view(ctx, c, with_snapshot=False)
        st = (c.snapshot or {}).get("student") or {}
        d["student_name_en"], d["student_name_gu"], d["gr_number"] = (
            st.get("name_en"),
            st.get("name_gu"),
            st.get("gr_number"),
        )
        out.append(d)
    return out


@router.get("/certificates/{cert_id}")
def get_certificate(cert_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    return _cert_view(ctx, ctx.records.get("student_certificate", cert_id))


def _cert_context(ctx: WorkspaceContext, cert_id) -> tuple[StudentCertificate, dict]:
    c = ctx.records.get("student_certificate", cert_id)
    data = ctx.records.to_dict("student_certificate", c)
    return c, template_context(data, reveal_sensitive=ctx.actor.can("student.sensitive.read"))


@router.get("/certificates/{cert_id}/html", response_class=HTMLResponse)
def certificate_html(cert_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    c, context = _cert_context(ctx, cert_id)
    return HTMLResponse(render_html(LAYOUTS[c.kind], context), headers={"Cache-Control": "no-store"})


@router.get("/certificates/{cert_id}/pdf")
def certificate_pdf(cert_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    c, context = _cert_context(ctx, cert_id)
    content = html_to_pdf(render_html(LAYOUTS[c.kind], context), footer_page_numbers=False)
    ctx.records.audit(
        "certificate.print",
        "student_certificate",
        c.id,
        {"format": "pdf", "sha256": hashlib.sha256(content).hexdigest()},
    )
    ctx.commit()
    name = c.certificate_number.replace("/", "-")
    return Response(
        content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{name}.pdf"', "Cache-Control": "no-store"},
    )


class RenderIn(BaseModel):
    template_id: uuid.UUID
    format: str = Field("docx", pattern="^(docx|pdf)$")


@router.post("/certificates/{cert_id}/render")
def certificate_with_template(cert_id: uuid.UUID, body: RenderIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Fill the school's own Word (or HTML) template with {{student.*}}, {{school.*}}, {{certificate.*}}."""
    ctx.require("document.generate")
    c, context = _cert_context(ctx, cert_id)
    tpl = ctx.records.get("document_template", body.template_id)
    if tpl.kind == "docx" and body.format == "docx":
        content, report = render_docx(LocalStorage(ctx.settings.storage_dir).get(tpl.file_key), context)
        missing, media = report.missing, DOCX
    elif tpl.kind == "html" and body.format == "pdf":
        try:
            content = render_pdf(tpl.html or "", context, page=tpl.page)
        except Exception as exc:  # jinja undefined variables etc.
            raise HTTPException(422, f"Template error: {exc}") from exc
        missing, media = [], "application/pdf"
    else:
        raise HTTPException(422, f"A {tpl.kind} template cannot produce {body.format}")
    ctx.records.audit(
        "certificate.print",
        "student_certificate",
        c.id,
        {"format": body.format, "template_id": str(tpl.id), "sha256": hashlib.sha256(content).hexdigest()},
    )
    ctx.commit()
    name = c.certificate_number.replace("/", "-")
    return Response(
        content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{name}.{body.format}"',
            "X-Missing-Fields": ",".join(missing)[:2000],
            "Cache-Control": "no-store",
        },
    )


# ---------------------------------------------------------------- attendance
class AttendanceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    school_id: uuid.UUID
    on_date: dt.date
    standard: str = Field(min_length=1, max_length=20)
    division: str = Field("", max_length=10)
    marks: dict[str, str] = Field(default_factory=dict)
    holiday: bool = False
    note: str | None = Field(None, max_length=1000)
    expected_version: int | None = None


def _current_class(ctx: WorkspaceContext, school_id, standard: str, division: str) -> list[Student]:
    stmt = ctx.records.query("student").where(
        Student.school_id == school_id, Student.current_standard == standard, Student.status == "studying"
    )
    if division:
        stmt = stmt.where(Student.division == division)
    else:
        stmt = stmt.where(or_(Student.division.is_(None), Student.division == ""))
    return list(ctx.db.scalars(stmt).all())


def class_roster(
    ctx: WorkspaceContext, school_id, standard: str, division: str, year: str, *, since: dt.date | None = None
) -> list[Student]:
    """Students of a standard/division in academic year ``year``.

    The enrolment history decides; in the running academic year, students of the class
    with no enrolment row for that year (new admissions) are added from the master.
    A year with no enrolment rows at all (data from before promotions were recorded)
    uses the current class. Students who left before ``since`` are not listed."""
    svc = ctx.records
    rows = ctx.db.scalars(
        svc.query("student_enrolment").where(
            StudentEnrolment.school_id == school_id, StudentEnrolment.academic_year == year
        )
    ).all()
    mine = {r.student_id: r for r in rows if r.standard == standard and (r.division or "") == division}
    students: list[Student] = []
    if mine:
        students = list(ctx.db.scalars(svc.query("student").where(Student.id.in_(list(mine)))).all())
    if not rows or year == year_label(ctx, school_id, dt.date.today()):
        enrolled = {r.student_id for r in rows}
        students += [s for s in _current_class(ctx, school_id, standard, division) if s.id not in enrolled]
    if since is not None:
        students = [s for s in students if not (s.status != "studying" and s.left_date and s.left_date < since)]
    roll = {sid: r.roll_number for sid, r in mine.items()}

    def key(s: Student):
        n = roll.get(s.id) if roll.get(s.id) is not None else s.roll_number
        return (n is None, n or 0, s.name_en)

    return sorted(students, key=key)


def _class_students(ctx: WorkspaceContext, school_id, standard: str, division: str, on: dt.date) -> list[Student]:
    return class_roster(ctx, school_id, standard, division, year_label(ctx, school_id, on), since=on)


def _day(ctx: WorkspaceContext, school_id, on: dt.date, standard: str, division: str) -> AttendanceDay | None:
    return ctx.db.scalars(
        ctx.records.query("attendance_day").where(
            AttendanceDay.school_id == school_id,
            AttendanceDay.on_date == on,
            AttendanceDay.standard == standard,
            AttendanceDay.division == division,
        )
    ).first()


def _brief(s: Student) -> dict:
    return {
        "id": str(s.id),
        "gr_number": s.gr_number,
        "roll_number": s.roll_number,
        "name_en": s.name_en,
        "name_gu": s.name_gu,
        "gender": s.gender,
    }


@router.get("/attendance")
def get_attendance(
    school_id: uuid.UUID,
    on_date: dt.date,
    standard: str = Query(min_length=1, max_length=20),
    division: str = Query("", max_length=10),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    _school(ctx, school_id)
    day = _day(ctx, school_id, on_date, standard, division)
    return {
        "students": [_brief(s) for s in _class_students(ctx, school_id, standard, division, on_date)],
        "day": ctx.records.to_dict("attendance_day", day) if day else None,
    }


@router.put("/attendance")
def save_attendance(body: AttendanceIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("attendance.write")
    _school(ctx, body.school_id)
    if body.on_date > dt.date.today():
        raise ServiceError("Attendance cannot be marked for a future date", code="invalid_dates")
    roster = _class_students(ctx, body.school_id, body.standard, body.division, body.on_date)
    allowed = {str(s.id) for s in roster}
    bad = [k for k, v in body.marks.items() if v not in ("P", "A") or k not in allowed]
    if bad:
        raise ServiceError(
            "Marks must be P or A for students of this class", code="invalid_marks", details={"ids": bad[:20]}
        )
    marks = {} if body.holiday else dict(body.marks)
    svc = ctx.records
    day = _day(ctx, body.school_id, body.on_date, body.standard, body.division)
    if day is None:
        day = svc.create(
            "attendance_day",
            {
                "school_id": str(body.school_id),
                "on_date": body.on_date.isoformat(),
                "standard": body.standard,
                "division": body.division,
                "marks": marks,
                "holiday": body.holiday,
                "note": body.note,
            },
        )
    else:
        day = svc.update(
            "attendance_day",
            day.id,
            {"marks": marks, "holiday": body.holiday, "note": body.note},
            expected_version=body.expected_version,
        )
    ctx.commit()
    return svc.to_dict("attendance_day", day)


def monthly_register(ctx: WorkspaceContext, school_id, standard: str, division: str, month: str) -> dict:
    try:
        year, mon = (int(x) for x in month.split("-"))
        first = dt.date(year, mon, 1)
    except ValueError as exc:
        raise ServiceError("month must be YYYY-MM", code="invalid_value") from exc
    ndays = calendar.monthrange(year, mon)[1]
    last = dt.date(year, mon, ndays)
    days = ctx.db.scalars(
        ctx.records.query("attendance_day").where(
            AttendanceDay.school_id == school_id,
            AttendanceDay.standard == standard,
            AttendanceDay.division == division,
            AttendanceDay.on_date >= first,
            AttendanceDay.on_date <= last,
        )
    ).all()
    by_day = {d.on_date.day: d for d in days}
    working = sorted(n for n, d in by_day.items() if not d.holiday)
    holidays = sorted(n for n, d in by_day.items() if d.holiday)
    # class membership in the month's academic year (enrolment history), not today's class
    academic_year = year_label(ctx, school_id, first)
    students = class_roster(ctx, school_id, standard, division, academic_year, since=first)
    # include students who have marks this month but have since left or moved class
    marked_ids = {sid for d in days for sid in (d.marks or {})}
    known = {str(s.id) for s in students}
    extra_ids = [uuid.UUID(x) for x in marked_ids - known]
    if extra_ids:
        students += list(ctx.db.scalars(ctx.records.query("student").where(Student.id.in_(extra_ids))).all())
    rows = []
    daily_present = {n: 0 for n in working}
    daily_absent = {n: 0 for n in working}
    for s in students:
        marks = {}
        for n in working:
            m = (by_day[n].marks or {}).get(str(s.id))
            if m:
                marks[str(n)] = m
                if m == "P":
                    daily_present[n] += 1
                else:
                    daily_absent[n] += 1
        present = sum(1 for m in marks.values() if m == "P")
        absent = sum(1 for m in marks.values() if m == "A")
        rows.append({**_brief(s), "marks": marks, "present": present, "absent": absent})
    return {
        "month": f"{year:04d}-{mon:02d}",
        "academic_year": academic_year,
        "days_in_month": ndays,
        "working_days": working,
        "holidays": holidays,
        "students": rows,
        "daily_present": {str(k): v for k, v in daily_present.items()},
        "daily_absent": {str(k): v for k, v in daily_absent.items()},
        "total_present": sum(daily_present.values()),
        "total_absent": sum(daily_absent.values()),
    }


@router.get("/attendance/monthly")
def attendance_monthly(
    school_id: uuid.UUID,
    month: str = Query(pattern=r"^\d{4}-\d{2}$"),
    standard: str = Query(min_length=1, max_length=20),
    division: str = Query("", max_length=10),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    _school(ctx, school_id)
    return monthly_register(ctx, school_id, standard, division, month)


@router.get("/attendance/monthly/export")
def attendance_monthly_export(
    school_id: uuid.UUID,
    month: str = Query(pattern=r"^\d{4}-\d{2}$"),
    standard: str = Query(min_length=1, max_length=20),
    division: str = Query("", max_length=10),
    lang: str = Query("gu", pattern="^(gu|en)$"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    school = _school(ctx, school_id)
    reg = monthly_register(ctx, school_id, standard, division, month)
    cols = [
        {"key": "roll_number", "label_en": "Roll", "label_gu": "ક્રમ", "type": "number"},
        {"key": "gr_number", "label_en": "G.R. No.", "label_gu": "જી.આર. નં.", "type": "text"},
        {"key": "name", "label_en": "Name", "label_gu": "નામ", "type": "text"},
    ]
    cols += [{"key": f"d{n}", "label_en": str(n), "label_gu": str(n), "type": "text"} for n in reg["working_days"]]
    cols += [
        {"key": "present", "label_en": "Present", "label_gu": "હાજર", "type": "number"},
        {"key": "absent", "label_en": "Absent", "label_gu": "ગેરહાજર", "type": "number"},
    ]
    rows = [
        {
            **r,
            "name": (r["name_gu"] or r["name_en"]) if lang == "gu" else r["name_en"],
            **{f"d{k}": v for k, v in r["marks"].items()},
        }
        for r in reg["students"]
    ]
    label = "હાજરી પત્રક" if lang == "gu" else "Attendance register"
    title = f"{school['name_gu' if lang == 'gu' else 'name_en'] or school['name_en']} — {label} {month} — {standard}"
    title += f" {division}" if division else ""
    content = render_xlsx(cols, rows, title=title, lang=lang, totals=["present", "absent"], sheet_name=month)
    ctx.records.audit("export.xlsx", "attendance_day", None, {"register": "attendance", "month": month})
    ctx.commit()
    return Response(
        content, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="attendance-{month}.xlsx"'}
    )


# --------------------------------------------------------- inward / outward
class CorrespondenceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID | None = None
    school_id: uuid.UUID
    direction: str = Field(pattern="^(inward|outward)$")
    entry_date: dt.date
    party: str = Field(min_length=1, max_length=300)
    subject: str = Field(min_length=1, max_length=4000)
    reference_number: str | None = Field(None, max_length=100)
    reference_date: dt.date | None = None
    file_number: str | None = Field(None, max_length=100)
    mode: str | None = Field(None, max_length=30)
    remarks: str | None = Field(None, max_length=4000)
    attachment_file_ids: list[str] = Field(default_factory=list, max_length=20)


class CorrespondencePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    party: str | None = Field(None, min_length=1, max_length=300)
    subject: str | None = Field(None, min_length=1, max_length=4000)
    reference_number: str | None = Field(None, max_length=100)
    reference_date: dt.date | None = None
    file_number: str | None = Field(None, max_length=100)
    mode: str | None = Field(None, max_length=30)
    remarks: str | None = Field(None, max_length=4000)
    attachment_file_ids: list[str] | None = Field(None, max_length=20)
    expected_version: int | None = None


def _corr_query(ctx, school_id, direction, year, q):
    stmt = ctx.records.query("correspondence").where(Correspondence.school_id == school_id)
    if direction:
        stmt = stmt.where(Correspondence.direction == direction)
    if year:
        stmt = stmt.where(Correspondence.register_year == year)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(
            or_(
                Correspondence.subject.ilike(like),
                Correspondence.party.ilike(like),
                Correspondence.reference_number.ilike(like),
                Correspondence.file_number.ilike(like),
            )
        )
    return stmt.order_by(Correspondence.register_year.desc(), Correspondence.serial_number.desc())


@router.get("/correspondence")
def list_correspondence(
    school_id: uuid.UUID,
    direction: str | None = Query(None, pattern="^(inward|outward)$"),
    year: int | None = Query(None, ge=1950, le=2100),
    q: str | None = Query(None, max_length=100),
    limit: int = Query(200, ge=1, le=2000),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    _school(ctx, school_id)
    rows = ctx.db.scalars(_corr_query(ctx, school_id, direction, year, q).limit(limit)).all()
    return [ctx.records.to_dict("correspondence", r) for r in rows]


@router.post("/correspondence", status_code=201)
def create_correspondence(body: CorrespondenceIn, ctx: WorkspaceContext = Depends(workspace_context)):
    _school(ctx, body.school_id)
    year = body.entry_date.year
    current = ctx.db.scalar(
        select(func.max(Correspondence.serial_number)).where(
            Correspondence.school_id == body.school_id,
            Correspondence.direction == body.direction,
            Correspondence.register_year == year,
        )
    )
    fields = body.model_dump(mode="json", exclude={"id"})
    obj = ctx.records.create(
        "correspondence", {**fields, "register_year": year, "serial_number": (current or 0) + 1}, record_id=body.id
    )
    ctx.commit()
    return ctx.records.to_dict("correspondence", obj)


@router.patch("/correspondence/{entry_id}")
def update_correspondence(
    entry_id: uuid.UUID, body: CorrespondencePatch, ctx: WorkspaceContext = Depends(workspace_context)
):
    fields = body.model_dump(mode="json", exclude_unset=True)
    expected = fields.pop("expected_version", None)
    obj = ctx.records.update("correspondence", entry_id, fields, expected_version=expected)
    ctx.commit()
    return ctx.records.to_dict("correspondence", obj)


@router.get("/correspondence/export")
def export_correspondence(
    school_id: uuid.UUID,
    direction: str = Query(pattern="^(inward|outward)$"),
    year: int = Query(ge=1950, le=2100),
    lang: str = Query("gu", pattern="^(gu|en)$"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    school = _school(ctx, school_id)
    rows = list(reversed(ctx.db.scalars(_corr_query(ctx, school_id, direction, year, None)).all()))
    party = ("Received from", "કોની પાસેથી") if direction == "inward" else ("Sent to", "કોને")
    cols = [
        {"key": "serial_number", "label_en": "No.", "label_gu": "ક્રમ", "type": "number"},
        {"key": "entry_date", "label_en": "Date", "label_gu": "તારીખ", "type": "date"},
        {"key": "party", "label_en": party[0], "label_gu": party[1], "type": "text"},
        {"key": "subject", "label_en": "Subject", "label_gu": "વિષય", "type": "text"},
        {"key": "reference_number", "label_en": "Reference No.", "label_gu": "સંદર્ભ નં.", "type": "text"},
        {"key": "reference_date", "label_en": "Reference date", "label_gu": "સંદર્ભ તારીખ", "type": "date"},
        {"key": "file_number", "label_en": "File No.", "label_gu": "ફાઇલ નં.", "type": "text"},
        {"key": "remarks", "label_en": "Remarks", "label_gu": "શેરો", "type": "text"},
    ]
    kind = {"inward": ("Inward register", "આવક રજીસ્ટર"), "outward": ("Outward register", "જાવક રજીસ્ટર")}[direction]
    title = f"{school['name_gu' if lang == 'gu' else 'name_en'] or school['name_en']} — "
    title += f"{kind[1] if lang == 'gu' else kind[0]} {year}"
    data = [ctx.records.to_dict("correspondence", r) for r in rows]
    content = render_xlsx(cols, data, title=title, lang=lang, sheet_name=f"{direction}-{year}")
    ctx.records.audit("export.xlsx", "correspondence", None, {"direction": direction, "year": year})
    ctx.commit()
    return Response(
        content,
        media_type=XLSX,
        headers={"Content-Disposition": f'attachment; filename="{direction}-register-{year}.xlsx"'},
    )


# ----------------------------------------------------------------- promotion
YEAR_LABEL = r"^\d{4}-\d{2}$"
RESULTS = "^(promote|detain|left|passed)$"
RESULT_STORED = {"promote": "promoted", "detain": "detained", "left": "left", "passed": "passed"}


class PromotionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    student_id: uuid.UUID
    result: str = Field(pattern=RESULTS)
    to_division: str | None = Field(None, max_length=10)
    remarks: str | None = Field(None, max_length=1000)


class PromotionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    school_id: uuid.UUID
    from_year: str = Field(pattern=YEAR_LABEL)
    to_year: str = Field(pattern=YEAR_LABEL)
    standard: str = Field(min_length=1, max_length=20)
    division: str = Field("", max_length=10)
    to_standard: str | None = Field(None, min_length=1, max_length=20)
    to_division: str = Field("", max_length=10)
    left_date: dt.date | None = None
    items: list[PromotionItem] = Field(min_length=1, max_length=1000)


def next_standard(standard: str) -> str | None:
    return str(int(standard) + 1) if standard.isdigit() else None


def _check_years(from_year: str, to_year: str) -> None:
    if int(to_year[:4]) != int(from_year[:4]) + 1:
        raise ServiceError("Promotion is from one academic year to the next", code="invalid_value")


def _enrolments(ctx: WorkspaceContext, school_id, year: str) -> dict:
    rows = ctx.db.scalars(
        ctx.records.query("student_enrolment").where(
            StudentEnrolment.school_id == school_id, StudentEnrolment.academic_year == year
        )
    ).all()
    return {r.student_id: r for r in rows}


def _promotion_roster(ctx: WorkspaceContext, school_id, standard, division, from_year, to_year):
    """Students of the class in ``from_year``: those enrolled there, plus students whose current
    class it is and who have no enrolment row for either year (not processed yet)."""
    a_rows, b_rows = _enrolments(ctx, school_id, from_year), _enrolments(ctx, school_id, to_year)
    ids = [sid for sid, r in a_rows.items() if r.standard == standard and (r.division or "") == division]
    students = list(ctx.db.scalars(ctx.records.query("student").where(Student.id.in_(ids))).all()) if ids else []
    students += [
        s for s in _current_class(ctx, school_id, standard, division) if s.id not in a_rows and s.id not in b_rows
    ]
    # students who left during the year are not promoted (unless this class was already processed)
    students = [s for s in students if s.status == "studying" or (s.id in a_rows and a_rows[s.id].result is not None)]
    students.sort(key=lambda s: (s.roll_number is None, s.roll_number or 0, s.name_en))
    return students, a_rows, b_rows


@router.get("/promotion/preview")
def promotion_preview(
    school_id: uuid.UUID,
    from_year: str = Query(pattern=YEAR_LABEL),
    to_year: str = Query(pattern=YEAR_LABEL),
    standard: str = Query(min_length=1, max_length=20),
    division: str = Query("", max_length=10),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    _school(ctx, school_id)
    _check_years(from_year, to_year)
    students, a_rows, b_rows = _promotion_roster(ctx, school_id, standard, division, from_year, to_year)
    svc = ctx.records
    out = []
    for s in students:
        a, b = a_rows.get(s.id), b_rows.get(s.id)
        processed = (a is not None and a.result is not None) or b is not None
        out.append(
            {
                **_brief(s),
                "status": s.status,
                "current_standard": s.current_standard,
                "division": s.division,
                "from_enrolment": svc.to_dict("student_enrolment", a) if a else None,
                "to_enrolment": svc.to_dict("student_enrolment", b) if b else None,
                "processed": processed,
                "suggested_result": None if processed else "promote",
            }
        )
    return {
        "from_year": from_year,
        "to_year": to_year,
        "standard": standard,
        "division": division,
        "suggested_to_standard": next_standard(standard),
        "students": out,
    }


def _year_end(ctx: WorkspaceContext, school_id, label: str) -> dt.date:
    y = ctx.db.scalars(
        ctx.records.query("academic_year").where(AcademicYear.school_id == school_id, AcademicYear.label == label)
    ).first()
    return y.end_date if y else dt.date(int(label[:4]) + 1, 5, 31)


@router.post("/promotion/apply", status_code=201)
def promotion_apply(body: PromotionIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Apply the year-end results of one class in a single audited batch."""
    ctx.require("student.write")
    _school(ctx, body.school_id)
    _check_years(body.from_year, body.to_year)
    students, a_rows, b_rows = _promotion_roster(
        ctx, body.school_id, body.standard, body.division, body.from_year, body.to_year
    )
    by_id = {s.id: s for s in students}
    given = [i.student_id for i in body.items]
    if len(set(given)) != len(given):
        raise ServiceError("A student is listed twice", code="invalid_value")
    extra = [str(x) for x in set(given) - set(by_id)]
    missing = [str(x) for x in set(by_id) - set(given)]
    if extra or missing:
        raise ServiceError(
            "Give a result for every student of the class, and only for them",
            code="roster_mismatch",
            details={"extra": extra[:50], "missing": missing[:50]},
        )
    done = [
        str(i.student_id)
        for i in body.items
        if (i.student_id in a_rows and a_rows[i.student_id].result is not None) or i.student_id in b_rows
    ]
    if done:
        raise ServiceError(
            "Some students were already promoted for this year", code="already_promoted", details={"ids": done[:50]}
        )
    if any(i.result == "promote" for i in body.items) and not body.to_standard:
        raise ServiceError("Choose the standard to promote to", code="invalid_value")
    leaving = body.left_date or _year_end(ctx, body.school_id, body.from_year)
    counts: dict[str, int] = {}
    for i in body.items:
        counts[RESULT_STORED[i.result]] = counts.get(RESULT_STORED[i.result], 0) + 1

    svc = ctx.records
    batch = svc.create(
        "promotion_batch",
        {
            "school_id": str(body.school_id),
            "from_year": body.from_year,
            "to_year": body.to_year,
            "standard": body.standard,
            "division": body.division,
            "to_standard": body.to_standard,
            "to_division": body.to_division,
            "counts": counts,
            "status": "applied",
            "applied_by": str(ctx.user.id),
            "applied_on": dt.date.today().isoformat(),
        },
    )
    for i in body.items:
        s = by_id[i.student_id]
        closing = {"result": RESULT_STORED[i.result], "promotion_batch_id": str(batch.id), "remarks": i.remarks}
        a = a_rows.get(s.id)
        if a is None:
            svc.create(
                "student_enrolment",
                {
                    **closing,
                    "school_id": str(body.school_id),
                    "student_id": str(s.id),
                    "academic_year": body.from_year,
                    "standard": body.standard,
                    "division": body.division,
                    "roll_number": s.roll_number,
                },
            )
        else:
            svc.update("student_enrolment", a.id, closing)
        if i.result in ("promote", "detain"):
            promoted = i.result == "promote"
            standard = body.to_standard if promoted else body.standard
            if promoted:
                division = i.to_division if i.to_division is not None else body.to_division
            else:
                division = body.division
            svc.create(
                "student_enrolment",
                {
                    "school_id": str(body.school_id),
                    "student_id": str(s.id),
                    "academic_year": body.to_year,
                    "standard": standard,
                    "division": division,
                    "promotion_batch_id": str(batch.id),
                },
            )
            if promoted:
                svc.update("student", s.id, {"current_standard": standard, "division": division})
        else:
            svc.update("student", s.id, {"status": i.result, "left_date": leaving.isoformat()})
    svc.audit(
        "student.promotion",
        "promotion_batch",
        batch.id,
        {"from_year": body.from_year, "to_year": body.to_year, "standard": body.standard, "counts": counts},
    )
    ctx.commit()
    return svc.to_dict("promotion_batch", batch)


@router.get("/promotion/batches")
def promotion_batches(school_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    _school(ctx, school_id)
    rows = ctx.db.scalars(
        ctx.records.query("promotion_batch")
        .where(PromotionBatch.school_id == school_id)
        .order_by(PromotionBatch.created_at.desc())
    ).all()
    return [ctx.records.to_dict("promotion_batch", b) for b in rows]


@router.get("/enrolments")
def class_list(
    school_id: uuid.UUID,
    academic_year: str = Query(pattern=YEAR_LABEL),
    standard: str = Query(min_length=1, max_length=20),
    division: str = Query("", max_length=10),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    """Class list of a standard/division in an academic year, from the enrolment history."""
    _school(ctx, school_id)
    rows = _enrolments(ctx, school_id, academic_year)
    students = class_roster(ctx, school_id, standard, division, academic_year)
    return [{**_brief(s), "status": s.status, "result": rows[s.id].result if s.id in rows else None} for s in students]
