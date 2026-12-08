"""Salary (Part 13): salary packs, monthly runs with maker-checker and locking, arrears,
register / pay bill / pay slip / annual statement, XLSX export, the increment and pay
fixation helpers, posting approved pay changes to the employee master, and bank advice.
Income tax (TDS estimate) is in ``salary_tax.py``.

Pay rules (pay matrix, rates, slabs, rounding) are data in an approved, versioned salary
pack. A run is prepared (draft), checked by a second person (checked) and locked; checked
and locked runs are frozen, including against sync pushes. Corrections after locking are
made through an arrear run.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import uuid
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import or_, select

from app.core import crypto
from app.core.db import utcnow
from app.documents.formatting import rupees_in_words
from app.documents.xlsx_renderer import render_xlsx
from app.forms.engine import to_jsonable
from app.models import Employee, LeaveApplication, SalaryLine, SalaryPack, SalaryRun, School, ServiceEvent
from app.salary.engine import (
    NOTICE_EN,
    NOTICE_GU,
    ZERO,
    analyze_pack,
    compute_bill,
    dec,
    fmt,
    head_difference,
    increment_date,
    input_keys,
    month_bounds,
    overlap_days,
    pay_context,
    propose_fixation,
    propose_increment,
    run_context,
    totals_from_heads,
    typed_master,
)
from app.salary.pack import HEAD_KINDS, TOTALS, SalaryPackDefinition
from app.sync.service import Forbidden, ServiceError

from .deps import WorkspaceContext, workspace_context
from .formulas import _custom_types, make_resolver

router = APIRouter(prefix="/salary", tags=["salary"])
SAMPLE = Path(__file__).resolve().parent.parent / "salary" / "packs" / "gujarat_salary_sample.json"
# Employee fields kept in a line's snapshot (never Aadhaar/PAN/bank account numbers).
SNAPSHOT_FIELDS = (
    "id",
    "employee_code",
    "name_en",
    "name_gu",
    "designation",
    "pay_level",
    "basic_pay",
    "pension_scheme",
    "gpf_number",
    "pran",
    "school_id",
    "joining_date",
)
MONTHS_GU = ["જાન્યુઆરી", "ફેબ્રુઆરી", "માર્ચ", "એપ્રિલ", "મે", "જૂન", "જુલાઈ", "ઓગસ્ટ", "સપ્ટેમ્બર", "ઓક્ટોબર", "નવેમ્બર", "ડિસેમ્બર"]


def _notice() -> dict:
    return {"notice_en": NOTICE_EN, "notice_gu": NOTICE_GU}


def _pack_def(definition: dict) -> SalaryPackDefinition:
    try:
        return SalaryPackDefinition.model_validate(definition)
    except ValidationError as exc:
        raise HTTPException(422, detail={"code": "invalid_salary_pack", "errors": exc.errors(include_url=False)})


def _pack_view(ctx: WorkspaceContext, p: SalaryPack, with_analysis: bool = False) -> dict:
    data = ctx.records.to_dict("salary_pack", p)
    if with_analysis:
        try:
            data["analysis_errors"] = analyze_pack(
                SalaryPackDefinition.model_validate(p.definition), _custom_types(ctx)
            )
        except ValidationError as exc:
            data["analysis_errors"] = [{"field": "definition", "message": str(exc)}]
    return data


def _heads_view(pack: SalaryPackDefinition) -> list[dict]:
    return [
        {
            "key": h.key,
            "kind": h.kind,
            "label_en": h.label_en,
            "label_gu": h.label_gu,
            "short_en": h.short_en,
            "short_gu": h.short_gu,
            "manual": h.manual,
            "overridable": h.overridable,
            "rounding": h.rounding.label(),
            "caps": h.caps_label(),
        }
        for h in pack.heads
    ]


def _inputs_view(pack: SalaryPackDefinition) -> list[dict]:
    return [
        {"key": i.key, "label_en": i.label_en, "label_gu": i.label_gu, "type": i.type, "source": i.source}
        for i in pack.inputs
    ]


# ================================================================== packs
class PackIn(BaseModel):
    key: str = Field(pattern="^[a-z][a-z0-9_]{0,62}$")
    name_en: str = Field(max_length=300)
    name_gu: str | None = Field(None, max_length=300)
    state: str = Field("GJ", max_length=10)
    effective_from: dt.date
    effective_to: dt.date | None = None
    definition: dict


class PackPatch(BaseModel):
    name_en: str | None = Field(None, max_length=300)
    name_gu: str | None = Field(None, max_length=300)
    effective_from: dt.date | None = None
    effective_to: dt.date | None = None
    definition: dict | None = None
    expected_version: int | None = None


@router.get("/packs")
def list_packs(ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    rows = ctx.db.scalars(svc.query("salary_pack").order_by(SalaryPack.key, SalaryPack.pack_version.desc())).all()
    return [
        {k: v for k, v in svc.to_dict("salary_pack", p).items() if k != "definition"}
        | {"heads": len((p.definition or {}).get("heads", []))}
        for p in rows
    ]


@router.get("/packs/{pack_id}")
def get_pack(pack_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    return _pack_view(ctx, ctx.records.get("salary_pack", pack_id), with_analysis=True)


@router.post("/packs", status_code=201)
def create_pack(body: PackIn, ctx: WorkspaceContext = Depends(workspace_context)):
    _pack_def(body.definition)
    p = ctx.records.create("salary_pack", {**body.model_dump(mode="json"), "status": "draft", "pack_version": 1})
    ctx.commit()
    return _pack_view(ctx, p, with_analysis=True)


@router.post("/packs/import-sample", status_code=201)
def import_sample(ctx: WorkspaceContext = Depends(workspace_context)):
    """Create a DRAFT pack from the bundled Gujarat sample (values marked VERIFY)."""
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    p = ctx.records.create("salary_pack", {**data, "status": "draft", "pack_version": 1})
    ctx.records.audit("salary_pack.import_sample", "salary_pack", p.id, {"key": data["key"]})
    ctx.commit()
    return _pack_view(ctx, p, with_analysis=True)


@router.patch("/packs/{pack_id}")
def update_pack(pack_id: uuid.UUID, body: PackPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    fields = body.model_dump(mode="json", exclude_unset=True)
    expected = fields.pop("expected_version", None)
    if "definition" in fields:
        _pack_def(fields["definition"])
    p = ctx.records.update("salary_pack", pack_id, fields, expected_version=expected)
    ctx.commit()
    return _pack_view(ctx, p, with_analysis=True)


class NoteIn(BaseModel):
    note: str = Field(min_length=5, max_length=2000, description="What was verified, against which GRs")


@router.post("/packs/{pack_id}/approve")
def approve_pack(pack_id: uuid.UUID, body: NoteIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("salary.rules.manage")
    svc = ctx.records
    p = svc.get("salary_pack", pack_id)
    if p.status != "draft":
        raise Forbidden(f"Only a draft can be approved (this pack is {p.status})")
    errors = analyze_pack(_pack_def(p.definition), _custom_types(ctx))
    if errors:
        raise ServiceError("The salary pack has formula errors", code="salary_pack_errors", details={"errors": errors})
    self_approved = p.updated_by == ctx.user.id
    if self_approved and ctx.membership.role != "owner":
        raise Forbidden("A salary pack must be approved by someone other than its last editor")
    p = svc.update(
        "salary_pack",
        pack_id,
        {
            "status": "approved",
            "approved_by": str(ctx.user.id),
            "approved_at": utcnow().isoformat(),
            "approval_note": body.note,
        },
    )
    svc.audit("salary_pack.approve", "salary_pack", p.id, {"self_approved": self_approved, "note": body.note})
    ctx.commit()
    return _pack_view(ctx, p)


@router.post("/packs/{pack_id}/new-version", status_code=201)
def new_version(pack_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    p = svc.get("salary_pack", pack_id)
    latest = ctx.db.scalars(
        svc.query("salary_pack").where(SalaryPack.key == p.key).order_by(SalaryPack.pack_version.desc())
    ).first()
    n = svc.create(
        "salary_pack",
        {
            "key": p.key,
            "pack_version": latest.pack_version + 1,
            "name_en": p.name_en,
            "name_gu": p.name_gu,
            "state": p.state,
            "effective_from": p.effective_from.isoformat(),
            "effective_to": p.effective_to.isoformat() if p.effective_to else None,
            "definition": p.definition,
            "status": "draft",
        },
    )
    ctx.commit()
    return _pack_view(ctx, n, with_analysis=True)


@router.post("/packs/{pack_id}/retire")
def retire_pack(pack_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("salary.rules.manage")
    p = ctx.records.update("salary_pack", pack_id, {"status": "retired"}, unlock=True)
    ctx.records.audit("salary_pack.retire", "salary_pack", p.id)
    ctx.commit()
    return _pack_view(ctx, p)


class TryIn(BaseModel):
    employee_id: uuid.UUID
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    city_class: str | None = Field(None, max_length=10)
    inputs: dict = Field(default_factory=dict)
    definition: dict | None = None  # unsaved edits from the pack editor


@router.post("/packs/{pack_id}/try")
def try_pack(pack_id: uuid.UUID, body: TryIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Calculate one employee's bill with a pack (draft allowed). Nothing is stored."""
    p = ctx.records.get("salary_pack", pack_id)
    pack = _pack_def(body.definition if body.definition is not None else p.definition)
    emp = ctx.records.get("employee", body.employee_id)
    city = _city(pack, body.city_class)
    master = _master(ctx, pack, emp, body.year, body.month, city)
    res = compute_bill(
        pack, master, body.inputs, {}, resolver=make_resolver(ctx, master), custom_master=_custom_types(ctx)
    )
    return res.as_dict() | {
        "trace": res.trace,
        "heads_meta": _heads_view(pack),
        "pack_status": p.status,
        **_notice(),
    }


def effective_pack(ctx: WorkspaceContext, on: dt.date) -> SalaryPack | None:
    stmt = ctx.records.query("salary_pack").where(
        SalaryPack.status == "approved",
        SalaryPack.effective_from <= on,
        or_(SalaryPack.effective_to.is_(None), SalaryPack.effective_to >= on),
    )
    return ctx.db.scalars(stmt.order_by(SalaryPack.effective_from.desc(), SalaryPack.pack_version.desc())).first()


def _approved_pack(ctx: WorkspaceContext, pack_id, on: dt.date) -> SalaryPack:
    if pack_id:
        p = ctx.records.get("salary_pack", pack_id)
    else:
        p = effective_pack(ctx, on)
        if p is None:
            raise ServiceError(
                "No approved salary pack is in force for this month. Import the sample under Salary → Pay rules "
                "and have it approved.",
                code="no_salary_pack",
            )
    if p.status != "approved":
        raise Forbidden("Only an approved salary pack can be used for a salary run")
    return p


# ================================================================ computing
def _city(pack: SalaryPackDefinition, city: str | None) -> str:
    c = (city or pack.default_city_class).strip().upper()
    if c not in pack.city_classes:
        raise ServiceError(f"City class must be one of {', '.join(pack.city_classes)}", code="invalid_city_class")
    return c


def _lwp_days(ctx: WorkspaceContext, pack: SalaryPackDefinition, emp_id, year: int, month: int) -> Decimal:
    """Approved leave without pay (pack lwp_leave_types) falling in the month."""
    if not pack.lwp_leave_types:
        return ZERO
    start, end = month_bounds(year, month)
    apps = ctx.db.scalars(
        select(LeaveApplication).where(
            LeaveApplication.deleted_at.is_(None),
            LeaveApplication.employee_id == emp_id,
            LeaveApplication.status == "approved",
            LeaveApplication.leave_type.in_(pack.lwp_leave_types),
            LeaveApplication.from_date <= end,
            LeaveApplication.to_date >= start,
        )
    ).all()
    total = ZERO
    for a in apps:
        if a.from_date >= start and a.to_date <= end:
            total += Decimal(a.days)
        else:
            total += Decimal(overlap_days(a.from_date, a.to_date, start, end))
    return total


def _master(ctx: WorkspaceContext, pack: SalaryPackDefinition, emp: Employee, year: int, month: int, city: str):
    svc = ctx.records
    e = svc.to_dict("employee", emp)
    e["custom"] = e.get("custom") or {}
    master = {
        "employee": e,
        "pay": pay_context(pack, e),
        "run": run_context(year, month, city),
        "leave": {"lwp_days": _lwp_days(ctx, pack, emp.id, year, month)},
    }
    if emp.school_id:
        school = ctx.db.get(School, emp.school_id)
        if school is not None and school.deleted_at is None:
            master["school"] = svc.to_dict("school", school)
    return master


def _snapshot(master: dict) -> dict:
    snap = {k: master[k] for k in ("pay", "run", "leave") if k in master}
    snap["employee"] = {k: master["employee"].get(k) for k in SNAPSHOT_FIELDS}
    return to_jsonable(snap)


def _run_pack(ctx: WorkspaceContext, run: SalaryRun) -> tuple[SalaryPack, SalaryPackDefinition]:
    p = ctx.db.get(SalaryPack, run.pack_id)
    return p, SalaryPackDefinition.model_validate(p.definition)


def _compute_regular(ctx, run: SalaryRun, line: SalaryLine, pack: SalaryPackDefinition) -> tuple[dict, list]:
    emp = ctx.records.get("employee", line.employee_id)
    master = _master(ctx, pack, emp, run.year, run.month, run.city_class)
    res = compute_bill(
        pack,
        master,
        line.inputs or {},
        line.overrides or {},
        resolver=make_resolver(ctx, master),
        custom_master=_custom_types(ctx),
    )
    return res.as_dict() | {"kind": "regular", "master": _snapshot(master)}, res.trace


def _drawn_line(ctx, employee_id, year: int, month: int) -> tuple[SalaryRun, SalaryLine] | None:
    row = ctx.db.execute(
        select(SalaryRun, SalaryLine)
        .join(SalaryLine, SalaryLine.run_id == SalaryRun.id)
        .where(
            SalaryRun.deleted_at.is_(None),
            SalaryLine.deleted_at.is_(None),
            SalaryRun.kind == "regular",
            SalaryRun.status == "locked",
            SalaryRun.year == year,
            SalaryRun.month == month,
            SalaryLine.employee_id == employee_id,
        )
        .order_by(SalaryRun.locked_at.desc())
    ).first()
    return (row[0], row[1]) if row else None


def _months(start: dt.date, end: dt.date) -> list[tuple[int, int]]:
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _compute_arrear(ctx, run: SalaryRun, line: SalaryLine, pack: SalaryPackDefinition) -> tuple[dict, list]:
    """Due (revised pack) − drawn (locked regular run, else the base pack), month by month."""
    base = None
    if run.base_pack_id:
        base = SalaryPackDefinition.model_validate(ctx.db.get(SalaryPack, run.base_pack_id).definition)
    emp = ctx.records.get("employee", line.employee_id)
    custom = _custom_types(ctx)
    months, warnings, errors, trace = [], [], {}, []
    total = {h.key: ZERO for h in pack.heads}
    for y, m in _months(run.period_from, run.period_to):
        drawn_pair = _drawn_line(ctx, emp.id, y, m)
        if drawn_pair is not None:
            drun, dline = drawn_pair
            dc = dline.computed or {}
            drawn = dc.get("heads") or {}
            master = typed_master(dc.get("master") or {})
            master["employee"] = {**ctx.records.to_dict("employee", emp), **(master.get("employee") or {})}
            inputs, overrides, source = dline.inputs or {}, dline.overrides or {}, "locked_run"
        elif base is not None:
            master = _master(ctx, base, emp, y, m, run.city_class)
            inputs, overrides, source = {}, {}, "base_pack"
            b = compute_bill(base, master, {}, {}, resolver=make_resolver(ctx, master), custom_master=custom)
            if not b.ok:
                errors[f"{y}-{m:02d}"] = b.errors or b.analysis_errors
                continue
            drawn = b.heads
        else:
            warnings.append({"month": f"{y}-{m:02d}", "code": "no_drawn_salary"})
            continue
        due = compute_bill(pack, master, inputs, overrides, resolver=make_resolver(ctx, master), custom_master=custom)
        if not due.ok:
            errors[f"{y}-{m:02d}"] = due.errors or due.analysis_errors
            continue
        diff = head_difference(pack, drawn, due.heads)
        for k, v in diff.items():
            total[k] += dec(v) or ZERO
        months.append({"year": y, "month": m, "source": source, "drawn": drawn, "due": due.heads, "difference": diff})
        trace.append({"month": f"{y}-{m:02d}", "source": source, "difference": diff})
    heads = {k: fmt(v) for k, v in total.items()}
    for k, o in (line.overrides or {}).items():
        if k in heads:
            heads[k] = str(o.get("value"))
            trace.append({"field": k, "override": True, "result": o.get("value"), "reason": o.get("reason")})
    snap = {"employee": {k: ctx.records.to_dict("employee", emp).get(k) for k in SNAPSHOT_FIELDS}}
    computed = {
        "kind": "arrear",
        "ok": not errors,
        "heads": heads,
        "totals": totals_from_heads(pack, heads),
        "months": months,
        "errors": errors,
        "warnings": warnings,
        "master": to_jsonable(snap),
    }
    return computed, trace


def _store_line(ctx, run: SalaryRun, line: SalaryLine, pack: SalaryPackDefinition, extra: dict | None = None):
    fn = _compute_arrear if run.kind == "arrear" else _compute_regular
    computed, trace = fn(ctx, run, line, pack)
    computed["prepared_by"] = str(ctx.user.id)  # maker of the figures (status changes do not count)
    return ctx.records.update(
        "salary_line", line.id, {"computed": computed, "calculation_trace": trace, **(extra or {})}
    )


def _lines(ctx, run: SalaryRun) -> list[SalaryLine]:
    return list(
        ctx.db.scalars(
            ctx.records.query("salary_line").where(SalaryLine.run_id == run.id).order_by(SalaryLine.created_at)
        )
    )


def _run_totals(pack: SalaryPackDefinition, lines: list[SalaryLine]) -> dict:
    heads = {h.key: ZERO for h in pack.heads}
    totals = {k: ZERO for k in TOTALS}
    errors = 0
    for ln in lines:
        c = ln.computed or {}
        if not c.get("ok", False):
            errors += 1
        for k in heads:
            heads[k] += dec((c.get("heads") or {}).get(k)) or ZERO
        for k in totals:
            totals[k] += dec((c.get("totals") or {}).get(k)) or ZERO
    return {
        "heads": {k: fmt(v) for k, v in heads.items()},
        **{k: fmt(v) for k, v in totals.items()},
        "employees": len(lines),
        "lines_with_errors": errors,
    }


def _refresh_totals(ctx, run: SalaryRun, pack: SalaryPackDefinition) -> SalaryRun:
    return ctx.records.update("salary_run", run.id, {"totals": _run_totals(pack, _lines(ctx, run))})


def _require_draft(run: SalaryRun) -> None:
    if run.status != "draft":
        raise Forbidden(f"This salary run is {run.status} and can no longer be edited", code="locked")


def _emp_brief(ctx, emp_id) -> dict:
    e = ctx.db.get(Employee, emp_id)
    if e is None:
        return {}
    return {
        "employee_code": e.employee_code,
        "name_gu": e.name_gu,
        "name_en": e.name_en,
        "designation": e.designation,
    }


def _line_view(ctx, line: SalaryLine) -> dict:
    return ctx.records.to_dict("salary_line", line) | _emp_brief(ctx, line.employee_id)


def _run_view(ctx, run: SalaryRun, with_lines: bool = True) -> dict:
    data = ctx.records.to_dict("salary_run", run)
    p, pack = _run_pack(ctx, run)
    data["pack"] = {
        "id": str(p.id),
        "key": p.key,
        "version": p.pack_version,
        "name_en": p.name_en,
        "name_gu": p.name_gu,
    }
    data["heads"] = _heads_view(pack)
    data["inputs_meta"] = _inputs_view(pack)
    data["city_classes"] = pack.city_classes
    if run.school_id:
        s = ctx.db.get(School, run.school_id)
        data["school"] = {"id": str(s.id), "name_en": s.name_en, "name_gu": s.name_gu} if s else None
    if with_lines:
        data["lines"] = [_line_view(ctx, ln) for ln in _lines(ctx, run)]
    return data | _notice()


# =================================================================== runs
@router.get("/runs")
def list_runs(
    year: int | None = None,
    kind: str | None = Query(None, pattern="^(regular|arrear)$"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    svc = ctx.records
    stmt = svc.query("salary_run").order_by(SalaryRun.year.desc(), SalaryRun.month.desc(), SalaryRun.created_at.desc())
    if year:
        stmt = stmt.where(SalaryRun.year == year)
    if kind:
        stmt = stmt.where(SalaryRun.kind == kind)
    out = []
    for r in ctx.db.scalars(stmt.limit(500)):
        d = svc.to_dict("salary_run", r)
        s = ctx.db.get(School, r.school_id) if r.school_id else None
        d["school_name_gu"] = s.name_gu if s else None
        d["school_name_en"] = s.name_en if s else None
        out.append(d)
    return out


class RunIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    school_id: uuid.UUID | None = None
    pack_id: uuid.UUID | None = None
    city_class: str | None = Field(None, max_length=10)
    employee_ids: list[uuid.UUID] | None = None
    title: str | None = Field(None, max_length=300)
    remarks: str | None = Field(None, max_length=5000)


def _employees(ctx, school_id, employee_ids) -> list[Employee]:
    stmt = ctx.records.query("employee").order_by(Employee.employee_code, Employee.name_en)
    if employee_ids:
        stmt = stmt.where(Employee.id.in_(employee_ids))
    else:
        stmt = stmt.where(Employee.status == "active")
        if school_id:
            stmt = stmt.where(Employee.school_id == school_id)
    return list(ctx.db.scalars(stmt))


@router.post("/runs", status_code=201)
def create_run(body: RunIn, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    if body.school_id:
        svc.get("school", body.school_id)
    dup = ctx.db.scalars(
        svc.query("salary_run").where(
            SalaryRun.kind == "regular",
            SalaryRun.year == body.year,
            SalaryRun.month == body.month,
            SalaryRun.school_id.is_(None) if body.school_id is None else SalaryRun.school_id == body.school_id,
        )
    ).first()
    if dup is not None:
        raise ServiceError(
            "A salary run for this school and month already exists", code="duplicate_run", details={"id": str(dup.id)}
        )
    p = _approved_pack(ctx, body.pack_id, dt.date(body.year, body.month, 1))
    pack = SalaryPackDefinition.model_validate(p.definition)
    run = svc.create(
        "salary_run",
        {
            "kind": "regular",
            "year": body.year,
            "month": body.month,
            "school_id": str(body.school_id) if body.school_id else None,
            "title": body.title,
            "remarks": body.remarks,
            "pack_id": str(p.id),
            "pack_version": p.pack_version,
            "city_class": _city(pack, body.city_class),
            "prepared_by": str(ctx.user.id),
        },
    )
    for emp in _employees(ctx, body.school_id, body.employee_ids):
        line = svc.create("salary_line", {"run_id": str(run.id), "employee_id": str(emp.id)})
        _store_line(ctx, run, line, pack)
    run = _refresh_totals(ctx, run, pack)
    ctx.commit()
    return _run_view(ctx, run)


class ArrearIn(BaseModel):
    year: int = Field(ge=2000, le=2100)  # month of payment
    month: int = Field(ge=1, le=12)
    pack_id: uuid.UUID  # revised pack (due)
    base_pack_id: uuid.UUID | None = None  # drawn, for months without a locked run
    period_from: dt.date
    period_to: dt.date
    school_id: uuid.UUID | None = None
    city_class: str | None = Field(None, max_length=10)
    employee_ids: list[uuid.UUID] | None = None
    title: str | None = Field(None, max_length=300)
    remarks: str | None = Field(None, max_length=5000)


@router.post("/arrears", status_code=201)
def create_arrear_run(body: ArrearIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Arrear bill: for each month of the period, revised (due) minus drawn, head by head."""
    svc = ctx.records
    start, end = body.period_from.replace(day=1), body.period_to.replace(day=1)
    if end < start or len(_months(start, end)) > 60:
        raise ServiceError("The arrear period must run forwards and cover at most 60 months", code="invalid_period")
    if body.school_id:
        svc.get("school", body.school_id)
    p = _approved_pack(ctx, body.pack_id, start)
    if body.base_pack_id:
        _approved_pack(ctx, body.base_pack_id, start)
    pack = SalaryPackDefinition.model_validate(p.definition)
    run = svc.create(
        "salary_run",
        {
            "kind": "arrear",
            "year": body.year,
            "month": body.month,
            "school_id": str(body.school_id) if body.school_id else None,
            "title": body.title,
            "remarks": body.remarks,
            "pack_id": str(p.id),
            "pack_version": p.pack_version,
            "base_pack_id": str(body.base_pack_id) if body.base_pack_id else None,
            "period_from": start.isoformat(),
            "period_to": end.isoformat(),
            "city_class": _city(pack, body.city_class),
            "prepared_by": str(ctx.user.id),
        },
    )
    for emp in _employees(ctx, body.school_id, body.employee_ids):
        line = svc.create("salary_line", {"run_id": str(run.id), "employee_id": str(emp.id)})
        _store_line(ctx, run, line, pack)
    run = _refresh_totals(ctx, run, pack)
    ctx.commit()
    return _run_view(ctx, run)


@router.get("/runs/{run_id}")
def get_run(run_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    return _run_view(ctx, ctx.records.get("salary_run", run_id))


class RunPatch(BaseModel):
    title: str | None = Field(None, max_length=300)
    remarks: str | None = Field(None, max_length=5000)
    city_class: str | None = Field(None, max_length=10)
    expected_version: int | None = None


@router.patch("/runs/{run_id}")
def update_run(run_id: uuid.UUID, body: RunPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    run = svc.get("salary_run", run_id)
    _require_draft(run)
    fields = body.model_dump(exclude_unset=True)
    expected = fields.pop("expected_version", None)
    _, pack = _run_pack(ctx, run)
    if "city_class" in fields:
        fields["city_class"] = _city(pack, fields["city_class"])
    run = svc.update("salary_run", run_id, fields, expected_version=expected)
    if "city_class" in fields:
        for ln in _lines(ctx, run):
            _store_line(ctx, run, ln, pack)
        run = _refresh_totals(ctx, run, pack)
    ctx.commit()
    return _run_view(ctx, run)


@router.post("/runs/{run_id}/recompute")
def recompute_run(run_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    """Recalculate every line from the current employee master (draft runs only)."""
    svc = ctx.records
    run = svc.get("salary_run", run_id)
    _require_draft(run)
    _, pack = _run_pack(ctx, run)
    for ln in _lines(ctx, run):
        _store_line(ctx, run, ln, pack)
    run = _refresh_totals(ctx, run, pack)
    ctx.commit()
    return _run_view(ctx, run)


@router.delete("/runs/{run_id}")
def delete_run(run_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    run = svc.get("salary_run", run_id)
    _require_draft(run)
    for ln in _lines(ctx, run):
        svc.delete("salary_line", ln.id)
    svc.delete("salary_run", run.id)
    ctx.commit()
    return {"ok": True}


class LineIn(BaseModel):
    employee_id: uuid.UUID


@router.post("/runs/{run_id}/lines", status_code=201)
def add_line(run_id: uuid.UUID, body: LineIn, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    run = svc.get("salary_run", run_id)
    _require_draft(run)
    svc.get("employee", body.employee_id)
    if any(ln.employee_id == body.employee_id for ln in _lines(ctx, run)):
        raise ServiceError("This employee is already in the run", code="duplicate_line")
    _, pack = _run_pack(ctx, run)
    line = svc.create("salary_line", {"run_id": str(run.id), "employee_id": str(body.employee_id)})
    line = _store_line(ctx, run, line, pack)
    _refresh_totals(ctx, run, pack)
    ctx.commit()
    return _line_view(ctx, line)


def _line_run(ctx, line_id) -> tuple[SalaryLine, SalaryRun, SalaryPackDefinition]:
    line = ctx.records.get("salary_line", line_id)
    run = ctx.records.get("salary_run", line.run_id)
    _, pack = _run_pack(ctx, run)
    return line, run, pack


@router.delete("/lines/{line_id}")
def delete_line(line_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    line, run, pack = _line_run(ctx, line_id)
    _require_draft(run)
    ctx.records.delete("salary_line", line.id)
    _refresh_totals(ctx, run, pack)
    ctx.commit()
    return {"ok": True}


class LinePatch(BaseModel):
    inputs: dict | None = None
    remarks: str | None = Field(None, max_length=2000)
    expected_version: int | None = None


@router.patch("/lines/{line_id}")
def update_line(line_id: uuid.UUID, body: LinePatch, ctx: WorkspaceContext = Depends(workspace_context)):
    """Monthly variable inputs (LWP days, entered heads such as TDS or arrears)."""
    line, run, pack = _line_run(ctx, line_id)
    _require_draft(run)
    fields = body.model_dump(exclude_unset=True)
    expected = fields.pop("expected_version", None)
    if "inputs" in fields:
        allowed = input_keys(pack)
        unknown = set(fields["inputs"] or {}) - allowed
        if unknown:
            raise ServiceError(f"Unknown inputs: {', '.join(sorted(unknown))}", code="unknown_inputs")
        clean = {}
        for k, v in (fields["inputs"] or {}).items():
            if v in (None, ""):
                continue
            if dec(v) is None:
                raise ServiceError(f"'{k}' must be a number", code="invalid_value")
            clean[k] = str(v)
        fields["inputs"] = clean
    line = ctx.records.update("salary_line", line.id, fields, expected_version=expected)
    line = _store_line(ctx, run, line, pack)
    _refresh_totals(ctx, run, pack)
    ctx.commit()
    return _line_view(ctx, line)


class OverrideIn(BaseModel):
    head: str
    value: str | int | None = None  # None removes the override
    reason: str | None = Field(None, max_length=1000)


@router.post("/lines/{line_id}/override")
def override_line(line_id: uuid.UUID, body: OverrideIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Replace a calculated head by hand. A reason is mandatory and recorded in the audit log."""
    line, run, pack = _line_run(ctx, line_id)
    _require_draft(run)
    head = pack.head(body.head)
    if head is None:
        raise ServiceError(f"'{body.head}' is not a head of this salary pack", code="unknown_head")
    if not head.overridable:
        raise Forbidden(f"'{body.head}' cannot be overridden in this salary pack")
    overrides = dict(line.overrides or {})
    if body.value is None:
        overrides.pop(body.head, None)
    else:
        if dec(body.value) is None:
            raise ServiceError("The override must be an amount", code="invalid_value")
        if not body.reason or len(body.reason.strip()) < 5:
            raise ServiceError("Give a reason for the override (at least 5 characters)", code="reason_required")
        overrides[body.head] = {
            "value": str(body.value),
            "reason": body.reason.strip(),
            "by": str(ctx.user.id),
            "at": utcnow().isoformat(),
        }
    line = ctx.records.update("salary_line", line.id, {"overrides": overrides})
    ctx.records.audit(
        "salary_line.override",
        "salary_line",
        line.id,
        {"head": body.head, "value": body.value, "reason": body.reason, "removed": body.value is None},
    )
    line = _store_line(ctx, run, line, pack)
    _refresh_totals(ctx, run, pack)
    ctx.commit()
    return _line_view(ctx, line)


class CheckIn(BaseModel):
    note: str | None = Field(None, max_length=2000)


@router.post("/runs/{run_id}/check")
def check_run(run_id: uuid.UUID, body: CheckIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Second-person check. The run and its lines are frozen from here on."""
    ctx.require("salary.check")
    svc = ctx.records
    run = svc.get("salary_run", run_id)
    if run.status != "draft":
        raise Forbidden(f"Only a draft run can be checked (this run is {run.status})")
    lines = _lines(ctx, run)
    makers = {str(run.prepared_by)} | {(ln.computed or {}).get("prepared_by") for ln in lines}
    self_checked = str(ctx.user.id) in makers
    if self_checked and ctx.membership.role != "owner":
        raise Forbidden("A salary run must be checked by someone other than the person who prepared it")
    bad = [str(ln.employee_id) for ln in lines if not (ln.computed or {}).get("ok")]
    if bad:
        raise ServiceError("Some lines have calculation errors", code="run_errors", details={"employees": bad})
    if not lines:
        raise ServiceError("The run has no employees", code="empty_run")
    for ln in lines:
        svc.update("salary_line", ln.id, {"status": "frozen"})
    run = svc.update(
        "salary_run",
        run_id,
        {
            "status": "checked",
            "checked_by": str(ctx.user.id),
            "checked_at": utcnow().isoformat(),
            "check_note": body.note,
        },
    )
    svc.audit("salary_run.check", "salary_run", run.id, {"self_checked": self_checked, "note": body.note})
    ctx.commit()
    return _run_view(ctx, run)


class ReasonIn(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)


@router.post("/runs/{run_id}/return")
def return_run(run_id: uuid.UUID, body: ReasonIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Send a checked (not yet locked) run back to draft for corrections."""
    ctx.require("salary.check")
    svc = ctx.records
    run = svc.get("salary_run", run_id)
    if run.status != "checked":
        raise Forbidden(f"Only a checked run can be returned (this run is {run.status})")
    for ln in _lines(ctx, run):
        svc.update("salary_line", ln.id, {"status": "open"}, unlock=True)
    run = svc.update(
        "salary_run",
        run_id,
        {"status": "draft", "checked_by": None, "checked_at": None, "check_note": None},
        unlock=True,
    )
    svc.audit("salary_run.return", "salary_run", run.id, {"reason": body.reason})
    ctx.commit()
    return _run_view(ctx, run)


@router.post("/runs/{run_id}/lock")
def lock_run(run_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    """Final lock. A locked run is never edited again; corrections go through an arrear run."""
    ctx.require("salary.check")
    svc = ctx.records
    run = svc.get("salary_run", run_id)
    if run.status != "checked":
        raise Forbidden(f"Only a checked run can be locked (this run is {run.status})")
    run = svc.update(
        "salary_run",
        run_id,
        {"status": "locked", "locked_by": str(ctx.user.id), "locked_at": utcnow().isoformat()},
        unlock=True,
    )
    svc.audit("salary_run.lock", "salary_run", run.id, {"totals": run.totals})
    ctx.commit()
    return _run_view(ctx, run)


# ================================================================ reports
def _ordered_heads(pack: SalaryPackDefinition) -> list:
    return [h for k in HEAD_KINDS for h in pack.heads_of(k)]


def register_data(ctx, run: SalaryRun) -> dict:
    _, pack = _run_pack(ctx, run)
    rows = []
    for i, ln in enumerate(_lines(ctx, run), start=1):
        c = ln.computed or {}
        emp = (c.get("master") or {}).get("employee") or {}
        brief = _emp_brief(ctx, ln.employee_id)
        rows.append(
            {
                "sr": i,
                "line_id": str(ln.id),
                "employee_id": str(ln.employee_id),
                "employee_code": emp.get("employee_code") or brief.get("employee_code"),
                "name_gu": emp.get("name_gu") or brief.get("name_gu"),
                "name_en": emp.get("name_en") or brief.get("name_en"),
                "designation": emp.get("designation") or brief.get("designation"),
                "pay_level": emp.get("pay_level"),
                "basic_pay": emp.get("basic_pay"),
                "lwp_days": (c.get("values") or {}).get("lwp_days"),
                "overrides": sorted((ln.overrides or {}).keys()),
                **(c.get("heads") or {}),
                **(c.get("totals") or {}),
                "ok": c.get("ok", False),
            }
        )
    return {"run": ctx.records.to_dict("salary_run", run), "heads": _heads_view(pack), "rows": rows, **_notice()}


@router.get("/runs/{run_id}/register")
def register(run_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    return register_data(ctx, ctx.records.get("salary_run", run_id))


@router.get("/runs/{run_id}/bill")
def pay_bill(run_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    """Pay bill summary: head-wise totals of the run."""
    run = ctx.records.get("salary_run", run_id)
    _, pack = _run_pack(ctx, run)
    totals = _run_totals(pack, _lines(ctx, run))
    groups = {
        k: [
            {"key": h.key, "label_en": h.label_en, "label_gu": h.label_gu, "amount": totals["heads"][h.key]}
            for h in pack.heads_of(k)
        ]
        for k in HEAD_KINDS
    }
    net = dec(totals["net"]) or ZERO
    return {
        "run": ctx.records.to_dict("salary_run", run),
        "earnings": groups["earning"],
        "deductions": groups["deduction"],
        "employer": groups["employer"],
        **{k: totals[k] for k in TOTALS},
        "employees": totals["employees"],
        "net_in_words": rupees_in_words(net) if net >= 0 else None,
        **_notice(),
    }


@router.get("/runs/{run_id}/export.xlsx")
def export_register(
    run_id: uuid.UUID,
    lang: str = Query("gu", pattern="^(gu|en)$"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    """Salary register as XLSX: Gujarati headers, Indian number grouping, totals row."""
    run = ctx.records.get("salary_run", run_id)
    _, pack = _run_pack(ctx, run)
    data = register_data(ctx, run)
    cols = [
        {"key": "sr", "label_en": "Sr.", "label_gu": "ક્રમ", "type": "number"},
        {"key": "employee_code", "label_en": "Code", "label_gu": "કર્મચારી નં."},
        {"key": "name", "label_en": "Name", "label_gu": "નામ"},
        {"key": "designation", "label_en": "Designation", "label_gu": "હોદ્દો"},
        {"key": "pay_level", "label_en": "Level", "label_gu": "લેવલ"},
        {"key": "lwp_days", "label_en": "LWP days", "label_gu": "પગાર વગર દિવસ", "type": "decimal"},
    ]
    money = []
    for k in HEAD_KINDS:
        for h in pack.heads_of(k):
            cols.append(
                {
                    "key": h.key,
                    "label_en": h.short_en or h.label_en,
                    "label_gu": h.short_gu or h.label_gu,
                    "type": "currency",
                }
            )
            money.append(h.key)
        if k == "earning":
            cols.append({"key": "gross", "label_en": "Gross", "label_gu": "કુલ પગાર", "type": "currency"})
            money.append("gross")
        if k == "deduction":
            cols.append(
                {"key": "total_deductions", "label_en": "Deductions", "label_gu": "કુલ કપાત", "type": "currency"}
            )
            cols.append({"key": "net", "label_en": "Net pay", "label_gu": "ચોખ્ખો પગાર", "type": "currency"})
            money += ["total_deductions", "net"]
    rows = [r | {"name": (r["name_gu"] if lang == "gu" else None) or r["name_en"]} for r in data["rows"]]
    school = ctx.db.get(School, run.school_id) if run.school_id else None
    sname = (school.name_gu if lang == "gu" and school.name_gu else school.name_en) if school else ""
    if lang == "gu":
        kind = "તફાવત પત્રક" if run.kind == "arrear" else "પગાર પત્રક"
        title = f"{kind} — {MONTHS_GU[run.month - 1]} {run.year}" + (f" — {sname}" if sname else "")
    else:
        kind = "Arrear register" if run.kind == "arrear" else "Salary register"
        title = f"{kind} — {dt.date(run.year, run.month, 1):%B %Y}" + (f" — {sname}" if sname else "")
    content = render_xlsx(cols, rows, title=title, lang=lang, totals=money, sheet_name="Salary")
    ctx.records.audit("salary_run.export_xlsx", "salary_run", run.id, {"rows": len(rows)})
    ctx.commit()
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="salary-{run.year}-{run.month:02d}.xlsx"'},
    )


@router.get("/lines/{line_id}/slip")
def pay_slip(line_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    line, run, pack = _line_run(ctx, line_id)
    c = line.computed or {}
    heads = c.get("heads") or {}
    group = {
        k: [
            {
                "key": h.key,
                "label_en": h.label_en,
                "label_gu": h.label_gu,
                "amount": heads.get(h.key),
                "override": (line.overrides or {}).get(h.key),
            }
            for h in pack.heads_of(k)
        ]
        for k in HEAD_KINDS
    }
    school = ctx.db.get(School, run.school_id) if run.school_id else None
    totals = c.get("totals") or {}
    net = dec(totals.get("net"))
    return {
        "run": {
            "id": str(run.id),
            "kind": run.kind,
            "year": run.year,
            "month": run.month,
            "status": run.status,
            "period_from": run.period_from.isoformat() if run.period_from else None,
            "period_to": run.period_to.isoformat() if run.period_to else None,
        },
        "school": {"name_en": school.name_en, "name_gu": school.name_gu} if school else None,
        "employee": ((c.get("master") or {}).get("employee") or {}) | _emp_brief(ctx, line.employee_id),
        "pay": (c.get("master") or {}).get("pay"),
        "values": c.get("values") or {},
        "inputs": line.inputs or {},
        "earnings": group["earning"],
        "deductions": group["deduction"],
        "employer": group["employer"],
        "totals": totals,
        "months": c.get("months"),
        "net_in_words": rupees_in_words(net) if net is not None and net >= 0 else None,
        "ok": c.get("ok", False),
        "errors": c.get("errors"),
        "line_id": str(line.id),
        "employee_id": str(line.employee_id),
        **_notice(),
    }


@router.get("/employees/{employee_id}/statement")
def annual_statement(
    employee_id: uuid.UUID,
    fy: int = Query(ge=2000, le=2100, description="Financial year starting April of this year"),
    locked_only: bool = True,
    ctx: WorkspaceContext = Depends(workspace_context),
):
    """Annual salary statement: April–March, month by month (regular and arrear runs)."""
    ctx.require("salary.read")
    emp = ctx.records.get("employee", employee_id)
    months = [(fy, m) for m in range(4, 13)] + [(fy + 1, m) for m in range(1, 4)]
    stmt = (
        select(SalaryRun, SalaryLine)
        .join(SalaryLine, SalaryLine.run_id == SalaryRun.id)
        .where(
            SalaryRun.deleted_at.is_(None),
            SalaryLine.deleted_at.is_(None),
            SalaryLine.employee_id == emp.id,
            or_(*[(SalaryRun.year == y) & (SalaryRun.month == m) for y, m in months]),
        )
    )
    if locked_only:
        stmt = stmt.where(SalaryRun.status == "locked")
    found = ctx.db.execute(stmt).all()
    order = {ym: i for i, ym in enumerate(months)}
    found.sort(key=lambda rl: (order[(rl[0].year, rl[0].month)], rl[0].kind != "regular"))
    heads_meta: dict[str, dict] = {}
    packs: dict = {}
    rows = []
    totals: dict[str, Decimal] = {}
    for run, line in found:
        if run.pack_id not in packs:
            packs[run.pack_id] = SalaryPackDefinition.model_validate(ctx.db.get(SalaryPack, run.pack_id).definition)
        for h in _ordered_heads(packs[run.pack_id]):
            heads_meta.setdefault(h.key, _heads_view(packs[run.pack_id])[packs[run.pack_id].heads.index(h)])
        c = line.computed or {}
        values = {**(c.get("heads") or {}), **(c.get("totals") or {})}
        for k, v in values.items():
            totals[k] = totals.get(k, ZERO) + (dec(v) or ZERO)
        rows.append(
            {
                "year": run.year,
                "month": run.month,
                "run_id": str(run.id),
                "line_id": str(line.id),
                "kind": run.kind,
                "status": run.status,
                **values,
            }
        )
    return {
        "employee": _emp_brief(ctx, emp.id) | {"id": str(emp.id)},
        "fy": f"{fy}-{str(fy + 1)[2:]}",
        "heads": sorted(heads_meta.values(), key=lambda h: HEAD_KINDS.index(h["kind"])),
        "rows": rows,
        "totals": {k: fmt(v) for k, v in totals.items()},
        "locked_only": locked_only,
        **_notice(),
    }


# ============================================================= increments
def _existing_increment(ctx, emp_id, on: dt.date) -> ServiceEvent | None:
    return ctx.db.scalars(
        select(ServiceEvent).where(
            ServiceEvent.deleted_at.is_(None),
            ServiceEvent.employee_id == emp_id,
            ServiceEvent.event_type == "increment",
            ServiceEvent.effective_date == on,
            ServiceEvent.status != "cancelled",
        )
    ).first()


@router.get("/increments")
def increment_preview(
    year: int = Query(ge=2000, le=2100),
    school_id: uuid.UUID | None = None,
    ctx: WorkspaceContext = Depends(workspace_context),
):
    """Annual increment due on the pack's increment date: next cell in the same pay level."""
    ctx.require("salary.read")
    p = _approved_pack(ctx, None, dt.date(year, 1, 1))
    pack = SalaryPackDefinition.model_validate(p.definition)
    on = increment_date(pack, year)
    rows = []
    for emp in _employees(ctx, school_id, None):
        e = ctx.records.to_dict("employee", emp)
        prop = propose_increment(pack, e, on)
        ev = _existing_increment(ctx, emp.id, on)
        rows.append(
            {
                "employee_id": str(emp.id),
                "employee_code": emp.employee_code,
                "name_gu": emp.name_gu,
                "name_en": emp.name_en,
                "designation": emp.designation,
                "eligible": prop.eligible and ev is None,
                "reason": "already_entered" if ev is not None else prop.reason,
                "pay_level": prop.level,
                "cell_before": prop.cell_before,
                "cell_after": prop.cell_after,
                "pay_before": fmt(prop.pay_before),
                "pay_after": fmt(prop.pay_after),
                "service_event_id": str(ev.id) if ev else None,
            }
        )
    return {
        "date": on.isoformat(),
        "pack": {"id": str(p.id), "name_en": p.name_en, "name_gu": p.name_gu, "version": p.pack_version},
        "rows": rows,
        **_notice(),
    }


class IncrementIn(BaseModel):
    year: int = Field(ge=2000, le=2100)
    employee_ids: list[uuid.UUID] = Field(min_length=1, max_length=2000)
    order_number: str | None = Field(None, max_length=100)
    remarks: str | None = Field(None, max_length=1000)


@router.post("/increments", status_code=201)
def create_increments(body: IncrementIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Enter the annual increment in the service book as SUBMITTED entries (pay_after in
    details). They still need approval in the service book; the master basic pay is not changed."""
    ctx.require("salary.write")
    svc = ctx.records
    p = _approved_pack(ctx, None, dt.date(body.year, 1, 1))
    pack = SalaryPackDefinition.model_validate(p.definition)
    on = increment_date(pack, body.year)
    created, skipped = [], []
    for emp_id in body.employee_ids:
        emp = svc.get("employee", emp_id)
        prop = propose_increment(pack, svc.to_dict("employee", emp), on)
        if _existing_increment(ctx, emp.id, on) is not None:
            skipped.append({"employee_id": str(emp.id), "reason": "already_entered"})
            continue
        if not prop.eligible:
            skipped.append({"employee_id": str(emp.id), "reason": prop.reason})
            continue
        ev = svc.create(
            "service_event",
            {
                "employee_id": str(emp.id),
                "event_type": "increment",
                "effective_date": on.isoformat(),
                "order_number": body.order_number,
                "remarks": body.remarks or f"Annual increment: {fmt(prop.pay_before)} → {fmt(prop.pay_after)}",
                "details": {
                    "pay_before": fmt(prop.pay_before),
                    "pay_after": fmt(prop.pay_after),
                    "pay_level": prop.level,
                    "cell_before": prop.cell_before,
                    "cell_after": prop.cell_after,
                    "salary_pack_id": str(p.id),
                    "salary_pack_version": p.pack_version,
                },
                "entered_by": str(ctx.user.id),
                "status": "submitted",
            },
        )
        created.append(svc.to_dict("service_event", ev))
    svc.audit("salary.increments", None, None, {"date": on.isoformat(), "created": len(created)})
    ctx.commit()
    return {"date": on.isoformat(), "created": created, "skipped": skipped, **_notice()}


# ========================================================== pay fixation
class FixationPreviewIn(BaseModel):
    employee_id: uuid.UUID
    new_level: str = Field(min_length=1, max_length=20)
    effective_date: dt.date


class FixationIn(FixationPreviewIn):
    event_type: str = Field("promotion", pattern="^(promotion|pay_fixation)$")
    order_number: str | None = Field(None, max_length=100)
    order_date: dt.date | None = None
    issuing_authority: str | None = Field(None, max_length=200)
    remarks: str | None = Field(None, max_length=1000)


def _fixation(ctx, body: FixationPreviewIn):
    p = _approved_pack(ctx, None, body.effective_date)
    pack = SalaryPackDefinition.model_validate(p.definition)
    emp = ctx.records.get("employee", body.employee_id)
    prop = propose_fixation(pack, ctx.records.to_dict("employee", emp), body.new_level)
    return p, pack, emp, prop


@router.post("/fixation/preview")
def fixation_preview(body: FixationPreviewIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Pay on promotion per the pack's fixation rule. Nothing is stored."""
    ctx.require("salary.read")
    p, pack, _, prop = _fixation(ctx, body)
    return prop.as_dict() | {
        "rule": pack.pay_fixation.model_dump(mode="json"),
        "pack": {"id": str(p.id), "name_en": p.name_en, "name_gu": p.name_gu, "version": p.pack_version},
        "levels": [lv.key for lv in pack.pay_matrix.levels],
        **_notice(),
    }


@router.post("/fixation", status_code=201)
def create_fixation(body: FixationIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Enter the fixation in the service book as a SUBMITTED promotion / pay-fixation entry.
    It still needs approval in the service book; the employee master is not changed."""
    ctx.require("salary.write")
    svc = ctx.records
    p, pack, emp, prop = _fixation(ctx, body)
    if not prop.ok:
        raise ServiceError(
            "Pay cannot be fixed with the pack's rule", code="fixation_not_possible", details={"reason": prop.reason}
        )
    dup = ctx.db.scalars(
        select(ServiceEvent).where(
            ServiceEvent.deleted_at.is_(None),
            ServiceEvent.employee_id == emp.id,
            ServiceEvent.event_type == body.event_type,
            ServiceEvent.effective_date == body.effective_date,
            ServiceEvent.status != "cancelled",
        )
    ).first()
    if dup is not None:
        raise ServiceError(
            "This entry is already in the service book", code="duplicate_event", details={"id": str(dup.id)}
        )
    rule = pack.pay_fixation
    ev = svc.create(
        "service_event",
        {
            "employee_id": str(emp.id),
            "event_type": body.event_type,
            "effective_date": body.effective_date.isoformat(),
            "order_number": body.order_number,
            "order_date": body.order_date.isoformat() if body.order_date else None,
            "issuing_authority": body.issuing_authority,
            "remarks": body.remarks
            or f"Pay fixed on promotion: level {prop.level_before} ₹{fmt(prop.pay_before)} → "
            f"level {prop.level_after} ₹{fmt(prop.pay_after)}",
            "details": {
                "pay_before": fmt(prop.pay_before),
                "pay_after": fmt(prop.pay_after),
                "pay_level_before": prop.level_before,
                "pay_level": prop.level_after,
                "cell_before": prop.cell_before,
                "notional_cell": prop.notional_cell,
                "notional_pay": fmt(prop.notional_pay),
                "cell_after": prop.cell_after,
                "rule": rule.model_dump(mode="json"),
                "steps": prop.steps,
                "salary_pack_id": str(p.id),
                "salary_pack_version": p.pack_version,
            },
            "entered_by": str(ctx.user.id),
            "status": "submitted",
        },
    )
    svc.audit("salary.pay_fixation", "service_event", ev.id, {"employee_id": str(emp.id), **prop.as_dict()})
    ctx.commit()
    return svc.to_dict("service_event", ev) | _notice()


# ====================================================== apply to master
PAY_EVENT_TYPES = ("increment", "promotion", "pay_fixation")


class ApplyMasterIn(BaseModel):
    expected_employee_version: int | None = None
    # the master's basic pay differs from the entry's pay_before: apply anyway, with a reason
    confirm_mismatch: bool = False
    reason: str | None = Field(None, max_length=1000)


@router.post("/service-events/{event_id}/apply-to-master")
def apply_to_master(event_id: uuid.UUID, body: ApplyMasterIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Post an APPROVED increment / promotion / pay-fixation entry's pay to the employee
    master (basic pay and pay level). Explicit, once per entry, and audited."""
    ctx.require("employee.financial.write")
    svc = ctx.records
    ev = svc.get("service_event", event_id)
    if ev.event_type not in PAY_EVENT_TYPES:
        raise ServiceError("Only increment, promotion and pay fixation entries change pay", code="not_pay_event")
    if ev.status != "approved":
        raise Forbidden("Only an approved service book entry can be applied to the employee master")
    d = dict(ev.details or {})
    if d.get("applied_to_master"):
        raise ServiceError("This entry has already been applied to the employee master", code="already_applied")
    pay_after = dec(d.get("pay_after"))
    if pay_after is None or pay_after <= 0:
        raise ServiceError("The entry has no new pay (pay_after)", code="no_pay_after")
    emp = svc.get("employee", ev.employee_id)
    before, level_before = emp.basic_pay, emp.pay_level
    expected = dec(d.get("pay_before"))
    mismatch = expected is not None and before is not None and before != expected
    if mismatch:
        if not body.confirm_mismatch:
            raise ServiceError(
                "The employee's basic pay is no longer the pay before this entry",
                code="pay_changed",
                details={"basic_pay": fmt(before), "pay_before": fmt(expected)},
            )
        if not body.reason or len(body.reason.strip()) < 5:
            raise ServiceError("Give a reason for applying despite the difference", code="reason_required")
    fields = {"basic_pay": fmt(pay_after)}
    if d.get("pay_level"):
        fields["pay_level"] = str(d["pay_level"])
    emp = svc.update("employee", emp.id, fields, expected_version=body.expected_employee_version)
    applied = {
        "by": str(ctx.user.id),
        "at": utcnow().isoformat(),
        "employee_version": emp.version,
        "basic_pay_before": fmt(before),
        "pay_level_before": level_before,
        "reason": body.reason,
    }
    ev = svc.update("service_event", ev.id, {"details": {**d, "applied_to_master": applied}})
    svc.audit(
        "employee.apply_service_event",
        "employee",
        emp.id,
        {"service_event_id": str(ev.id), "event_type": ev.event_type, **fields, **applied, "mismatch": mismatch},
    )
    ctx.commit()
    return {"employee": svc.to_dict("employee", emp), "service_event": svc.to_dict("service_event", ev)}


# ========================================================== bank advice
ADVICE_TITLE_EN = "Bank advice — generic listing (not a bank upload file format)"
ADVICE_TITLE_GU = "બેંક એડવાઇસ — સામાન્ય યાદી (બેંક અપલોડ ફાઇલ ફોર્મેટ નથી)"


def bank_advice_data(ctx, run: SalaryRun) -> dict:
    sens = ctx.actor.can("employee.sensitive.read")
    rows, total, missing = [], ZERO, 0
    for i, ln in enumerate(_lines(ctx, run), start=1):
        e = ctx.db.get(Employee, ln.employee_id)
        net = dec(((ln.computed or {}).get("totals") or {}).get("net")) or ZERO
        account = e.bank_account_number if e is not None else None
        problems = [k for k, v in (("account", account), ("ifsc", e.bank_ifsc if e else None)) if not v]
        if problems:
            missing += 1
        total += net
        rows.append(
            {
                "sr": i,
                "employee_id": str(ln.employee_id),
                "employee_code": e.employee_code if e else None,
                "name_en": e.name_en if e else None,
                "name_gu": e.name_gu if e else None,
                "bank_name": e.bank_name if e else None,
                "ifsc": e.bank_ifsc if e else None,
                "account": crypto.mask(account) if sens and account else None,
                "net": fmt(net),
                "missing": problems,
            }
        )
    return {
        "run": ctx.records.to_dict("salary_run", run),
        "title_en": ADVICE_TITLE_EN,
        "title_gu": ADVICE_TITLE_GU,
        "accounts_shown": sens,
        "rows": rows,
        "total": fmt(total),
        "rows_missing_bank_details": missing,
        **_notice(),
    }


@router.get("/runs/{run_id}/bank-advice")
def bank_advice(
    run_id: uuid.UUID,
    format: str = Query("json", pattern="^(json|xlsx|csv)$"),
    lang: str = Query("gu", pattern="^(gu|en)$"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    """Net pay per employee with bank and IFSC, for a LOCKED run. Account numbers are shown
    masked, and only to users who may see employees' sensitive fields."""
    run = ctx.records.get("salary_run", run_id)
    if run.status != "locked":
        raise Forbidden("A bank advice is prepared only from a locked salary run", code="not_locked")
    data = bank_advice_data(ctx, run)
    ctx.records.audit("salary_run.bank_advice", "salary_run", run.id, {"format": format, "rows": len(data["rows"])})
    ctx.commit()
    if format == "json":
        return data
    cols = [
        {"key": "sr", "label_en": "Sr.", "label_gu": "ક્રમ", "type": "number"},
        {"key": "employee_code", "label_en": "Code", "label_gu": "કર્મચારી નં."},
        {"key": "name", "label_en": "Name", "label_gu": "નામ"},
        {"key": "bank_name", "label_en": "Bank", "label_gu": "બેંક"},
        {"key": "ifsc", "label_en": "IFSC", "label_gu": "IFSC"},
        {"key": "account", "label_en": "Account (masked)", "label_gu": "ખાતા નં. (છુપાવેલ)"},
        {"key": "net", "label_en": "Net pay", "label_gu": "ચોખ્ખો પગાર", "type": "currency"},
    ]
    rows = [r | {"name": (r["name_gu"] if lang == "gu" else None) or r["name_en"]} for r in data["rows"]]
    stem = f"bank-advice-{run.year}-{run.month:02d}"
    if format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow([data["title_gu"] if lang == "gu" else data["title_en"]])
        w.writerow([(c["label_gu"] if lang == "gu" else c["label_en"]) for c in cols])
        for r in rows:
            w.writerow(["" if r.get(c["key"]) is None else r[c["key"]] for c in cols])
        w.writerow(["", "", "કુલ / Total" if lang == "gu" else "Total", "", "", "", data["total"]])
        return Response(
            content="﻿" + buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{stem}.csv"'},
        )
    month = f"{MONTHS_GU[run.month - 1]} {run.year}" if lang == "gu" else f"{dt.date(run.year, run.month, 1):%B %Y}"
    title = f"{data['title_gu'] if lang == 'gu' else data['title_en']} — {month}"
    content = render_xlsx(cols, rows, title=title, lang=lang, totals=["net"], sheet_name="Bank advice")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{stem}.xlsx"'},
    )
