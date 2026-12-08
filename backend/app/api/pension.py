"""Pension and retirement: rule packs, pension case worksheets, retirement calendar.

Rule packs hold all rule values and formulas (nothing is hard-coded). Only an
approved pack can be used for a case; approved packs are frozen and changed by
creating a new version. A case is prepared by one person and verified by another.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import or_

from app.core.db import utcnow
from app.models import Employee, PensionCase, RulePack
from app.pension.engine import NOTICE_EN, NOTICE_GU, analyze_pack, compute_case
from app.pension.rules import PackDefinition
from app.pension.service_summary import as_of, service_summary
from app.sync.service import Forbidden, ServiceError
from app.workflow import gate

from .deps import WorkspaceContext, workspace_context
from .formulas import _custom_types, make_resolver, master_context

router = APIRouter(prefix="/pension", tags=["pension & retirement"])

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "pension" / "packs"
RETIREMENT_TYPES = ("superannuation", "voluntary", "invalid", "compulsory", "death")


def _pack_def(definition: dict) -> PackDefinition:
    try:
        return PackDefinition.model_validate(definition)
    except ValidationError as exc:
        raise HTTPException(422, detail={"code": "invalid_rule_pack", "errors": exc.errors(include_url=False)})


def _pack_view(ctx: WorkspaceContext, p: RulePack, with_analysis: bool = False) -> dict:
    data = ctx.records.to_dict("rule_pack", p)
    if with_analysis:
        try:
            data["analysis_errors"] = analyze_pack(PackDefinition.model_validate(p.definition), _custom_types(ctx))
        except ValidationError as exc:
            data["analysis_errors"] = [{"field": "definition", "message": str(exc)}]
    return data


# ================================================================ rule packs
class PackIn(BaseModel):
    key: str = Field(pattern="^[a-z][a-z0-9_]{0,62}$")
    name_en: str = Field(max_length=300)
    name_gu: str | None = Field(None, max_length=300)
    scheme: str = Field(max_length=20)
    state: str = Field("GJ", max_length=10)
    effective_from: dt.date
    effective_to: dt.date | None = None
    definition: dict


class PackPatch(BaseModel):
    name_en: str | None = Field(None, max_length=300)
    name_gu: str | None = Field(None, max_length=300)
    scheme: str | None = Field(None, max_length=20)
    effective_from: dt.date | None = None
    effective_to: dt.date | None = None
    definition: dict | None = None
    expected_version: int | None = None


@router.get("/packs")
def list_packs(ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    rows = ctx.db.scalars(svc.query("rule_pack").order_by(RulePack.key, RulePack.pack_version.desc())).all()
    return [
        {k: v for k, v in svc.to_dict("rule_pack", p).items() if k != "definition"}
        | {"rules": len((p.definition or {}).get("rules", []))}
        for p in rows
    ]


@router.get("/packs/{pack_id}")
def get_pack(pack_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    return _pack_view(ctx, ctx.records.get("rule_pack", pack_id), with_analysis=True)


@router.post("/packs", status_code=201)
def create_pack(body: PackIn, ctx: WorkspaceContext = Depends(workspace_context)):
    _pack_def(body.definition)
    p = ctx.records.create("rule_pack", {**body.model_dump(mode="json"), "status": "draft", "pack_version": 1})
    ctx.commit()
    return _pack_view(ctx, p, with_analysis=True)


@router.post("/packs/import-sample", status_code=201)
def import_sample(ctx: WorkspaceContext = Depends(workspace_context)):
    """Create a DRAFT pack from the bundled Gujarat OPS sample, for review and approval."""
    data = json.loads((SAMPLE_DIR / "gujarat_ops_sample.json").read_text(encoding="utf-8"))
    p = ctx.records.create("rule_pack", {**data, "status": "draft", "pack_version": 1})
    ctx.records.audit("rule_pack.import_sample", "rule_pack", p.id, {"key": data["key"]})
    ctx.commit()
    return _pack_view(ctx, p, with_analysis=True)


@router.patch("/packs/{pack_id}")
def update_pack(pack_id: uuid.UUID, body: PackPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    fields = body.model_dump(mode="json", exclude_unset=True)
    expected = fields.pop("expected_version", None)
    if "definition" in fields:
        _pack_def(fields["definition"])
    p = ctx.records.update("rule_pack", pack_id, fields, expected_version=expected)
    ctx.commit()
    return _pack_view(ctx, p, with_analysis=True)


class ApproveIn(BaseModel):
    note: str = Field(min_length=5, max_length=2000, description="What was verified, against which GRs")


@router.post("/packs/{pack_id}/approve")
def approve_pack(pack_id: uuid.UUID, body: ApproveIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("pension.rules.approve")
    svc = ctx.records
    p = svc.get("rule_pack", pack_id)
    if p.status != "draft":
        raise Forbidden(f"Only a draft can be approved (this pack is {p.status})")
    errors = analyze_pack(_pack_def(p.definition), _custom_types(ctx))
    if errors:
        raise ServiceError("The rule pack has formula errors", code="rule_pack_errors", details={"errors": errors})
    self_approved = p.updated_by == ctx.user.id
    if self_approved and ctx.membership.role != "owner":
        raise Forbidden("A rule pack must be approved by someone other than its last editor")
    p = svc.update(
        "rule_pack",
        pack_id,
        {
            "status": "approved",
            "approved_by": str(ctx.user.id),
            "approved_at": utcnow().isoformat(),
            "approval_note": body.note,
        },
    )
    svc.audit("rule_pack.approve", "rule_pack", p.id, {"self_approved": self_approved, "note": body.note})
    ctx.commit()
    return _pack_view(ctx, p)


@router.post("/packs/{pack_id}/new-version", status_code=201)
def new_version(pack_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    """Copy a pack (usually an approved one) into a new draft version for changes."""
    svc = ctx.records
    p = svc.get("rule_pack", pack_id)
    latest = ctx.db.scalars(
        svc.query("rule_pack").where(RulePack.key == p.key).order_by(RulePack.pack_version.desc())
    ).first()
    n = svc.create(
        "rule_pack",
        {
            "key": p.key,
            "pack_version": latest.pack_version + 1,
            "name_en": p.name_en,
            "name_gu": p.name_gu,
            "scheme": p.scheme,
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
    ctx.require("pension.rules.approve")
    p = ctx.records.update("rule_pack", pack_id, {"status": "retired"}, unlock=True)
    ctx.records.audit("rule_pack.retire", "rule_pack", p.id)
    ctx.commit()
    return _pack_view(ctx, p)


class TryIn(BaseModel):
    employee_id: uuid.UUID | None = None
    inputs: dict = Field(default_factory=dict)
    definition: dict | None = None  # unsaved edits from the pack editor


@router.post("/packs/{pack_id}/try")
def try_pack(pack_id: uuid.UUID, body: TryIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Calculate with a pack (draft allowed) without creating a case. Nothing is stored."""
    p = ctx.records.get("rule_pack", pack_id)
    pack = _pack_def(body.definition if body.definition is not None else p.definition)
    master = _master(ctx, pack, body.employee_id, "superannuation")
    res = compute_case(
        pack, body.inputs, {}, master, {}, resolver=make_resolver(ctx, master), custom_master=_custom_types(ctx)
    )
    return _result(res, p, master) | {"pack_status": p.status}


# ===================================================================== cases
def _master(ctx: WorkspaceContext, pack: PackDefinition, employee_id, retirement_type: str) -> dict:
    master = master_context(ctx, employee_id) if employee_id else {}
    if employee_id:
        emp = ctx.records.get("employee", employee_id)
        summary = service_summary(ctx.db, emp, pack.service, ctx.records.query("service_event"))
        master["service"] = {k: v for k, v in summary.items() if not k.startswith("_")}
        master["service"]["periods"] = summary["_periods"]
        from .leave import encashable_balance

        master["leave"] = {"encashable_balance": encashable_balance(ctx, emp)}
    master["case"] = {"retirement_type": retirement_type}
    return master


def _result(res, pack: RulePack, master: dict) -> dict:
    return {
        "ok": res.ok,
        "values": res.values,
        "errors": res.errors,
        "analysis_errors": res.analysis_errors,
        "checklist": res.checklist,
        "missing_documents": res.missing_documents,
        "trace": res.trace,
        "non_qualifying_periods": (master.get("service") or {}).get("periods", []),
        "rule_pack": {
            "id": str(pack.id),
            "key": pack.key,
            "version": pack.pack_version,
            "name_en": pack.name_en,
            "name_gu": pack.name_gu,
            "status": pack.status,
        },
        "notice_en": NOTICE_EN,
        "notice_gu": NOTICE_GU,
    }


def _effective_pack(ctx: WorkspaceContext, scheme: str | None, on: dt.date) -> RulePack | None:
    stmt = ctx.records.query("rule_pack").where(
        RulePack.status == "approved",
        RulePack.effective_from <= on,
        or_(RulePack.effective_to.is_(None), RulePack.effective_to >= on),
    )
    if scheme:
        stmt = stmt.where(RulePack.scheme == scheme)
    return ctx.db.scalars(stmt.order_by(RulePack.effective_from.desc(), RulePack.pack_version.desc())).first()


def _compute(ctx: WorkspaceContext, case: PensionCase) -> tuple[dict, PackDefinition, RulePack]:
    rp = ctx.db.get(RulePack, case.rule_pack_id)
    pack = PackDefinition.model_validate(rp.definition)
    master = _master(ctx, pack, case.employee_id, case.retirement_type)
    res = compute_case(
        pack,
        case.inputs or {},
        case.overrides or {},
        master,
        case.checklist or {},
        resolver=make_resolver(ctx, master),
        custom_master=_custom_types(ctx),
    )
    return _result(res, rp, master), pack, rp


def _case_view(ctx: WorkspaceContext, case: PensionCase, recompute: bool = True) -> dict:
    data = ctx.records.to_dict("pension_case", case)
    rp = ctx.db.get(RulePack, case.rule_pack_id)
    if recompute and case.status != "verified":
        result, _, _ = _compute(ctx, case)
    else:  # a verified case shows exactly what was verified
        result = {**(case.computed or {}), "trace": case.calculation_trace}
    data["result"] = result
    data["pack"] = {
        "id": str(rp.id),
        "key": rp.key,
        "version": rp.pack_version,
        "status": rp.status,
        "name_en": rp.name_en,
        "name_gu": rp.name_gu,
        "definition": rp.definition,
    }
    emp = ctx.records.get("employee", case.employee_id)
    data["employee"] = {
        k: v
        for k, v in ctx.records.to_dict("employee", emp).items()
        if k in ("id", "employee_code", "name_gu", "name_en", "designation", "date_of_birth", "pension_scheme")
    }
    return data


def _store(ctx: WorkspaceContext, case: PensionCase, extra: dict | None = None) -> PensionCase:
    result, _, _ = _compute(ctx, case)
    stored = {k: v for k, v in result.items() if k != "trace"}
    return ctx.records.update(
        "pension_case", case.id, {"computed": stored, "calculation_trace": result["trace"], **(extra or {})}
    )


class CaseIn(BaseModel):
    employee_id: uuid.UUID
    rule_pack_id: uuid.UUID | None = None
    retirement_type: str = Field("superannuation", pattern="^(" + "|".join(RETIREMENT_TYPES) + ")$")
    inputs: dict = Field(default_factory=dict)


@router.get("/cases")
def list_cases(employee_id: uuid.UUID | None = None, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    stmt = svc.query("pension_case").order_by(PensionCase.updated_at.desc())
    if employee_id:
        stmt = stmt.where(PensionCase.employee_id == employee_id)
    out = []
    for c in ctx.db.scalars(stmt.limit(500)):
        emp = ctx.db.get(Employee, c.employee_id)
        computed = c.computed or {}
        out.append(
            {
                "id": str(c.id),
                "employee_id": str(c.employee_id),
                "employee_name_gu": emp.name_gu if emp else None,
                "employee_name_en": emp.name_en if emp else None,
                "employee_code": emp.employee_code if emp else None,
                "retirement_type": c.retirement_type,
                "status": c.status,
                "retirement_date": (computed.get("values") or {}).get("retirement_date"),
                "missing_documents": len(computed.get("missing_documents") or []),
                "errors": len(computed.get("errors") or {}),
                "version": c.version,
                "updated_at": c.updated_at.isoformat(),
            }
        )
    return out


@router.post("/cases", status_code=201)
def create_case(body: CaseIn, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    emp = svc.get("employee", body.employee_id)
    if body.rule_pack_id:
        rp = svc.get("rule_pack", body.rule_pack_id)
    else:
        on = emp.retirement_date or dt.date.today()
        rp = _effective_pack(ctx, emp.pension_scheme, on) or _effective_pack(ctx, None, on)
        if rp is None:
            raise ServiceError(
                "No approved pension rule pack is in force. Import or create one under Pension → Rule packs "
                "and have it approved.",
                code="no_rule_pack",
            )
    if rp.status != "approved":
        raise Forbidden("Only an approved rule pack can be used for a pension case")
    case = svc.create(
        "pension_case",
        {
            "employee_id": str(emp.id),
            "rule_pack_id": str(rp.id),
            "rule_pack_version": rp.pack_version,
            "retirement_type": body.retirement_type,
            "inputs": body.inputs,
        },
    )
    case = _store(ctx, case)
    gate.auto_start(ctx, "pension_case", case.id)
    ctx.commit()
    return _case_view(ctx, case)


@router.get("/cases/{case_id}")
def get_case(case_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    return _case_view(ctx, ctx.records.get("pension_case", case_id))


class CasePatch(BaseModel):
    inputs: dict | None = None
    checklist: dict | None = None
    retirement_type: str | None = Field(None, pattern="^(" + "|".join(RETIREMENT_TYPES) + ")$")
    remarks: str | None = Field(None, max_length=5000)
    expected_version: int | None = None


@router.patch("/cases/{case_id}")
def update_case(case_id: uuid.UUID, body: CasePatch, ctx: WorkspaceContext = Depends(workspace_context)):
    fields = body.model_dump(exclude_unset=True)
    expected = fields.pop("expected_version", None)
    svc = ctx.records
    case = svc.update("pension_case", case_id, fields, expected_version=expected)
    case = _store(ctx, case)
    ctx.commit()
    return _case_view(ctx, case)


class OverrideIn(BaseModel):
    key: str
    value: str | int | float | bool | None = None  # None removes the override
    reason: str | None = Field(None, max_length=1000)


@router.post("/cases/{case_id}/override")
def override(case_id: uuid.UUID, body: OverrideIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Replace a calculated value by hand. A reason is mandatory and recorded in the audit log."""
    svc = ctx.records
    case = svc.get("pension_case", case_id)
    rp = ctx.db.get(RulePack, case.rule_pack_id)
    rule = next((r for r in PackDefinition.model_validate(rp.definition).rules if r.key == body.key), None)
    if rule is None:
        raise ServiceError(f"'{body.key}' is not a calculated value of this rule pack", code="unknown_rule")
    if not rule.overridable:
        raise Forbidden(f"'{body.key}' cannot be overridden in this rule pack")
    overrides = dict(case.overrides or {})
    if body.value is None:
        overrides.pop(body.key, None)
    else:
        if not body.reason or len(body.reason.strip()) < 5:
            raise ServiceError("Give a reason for the override (at least 5 characters)", code="reason_required")
        overrides[body.key] = {
            "value": body.value,
            "reason": body.reason.strip(),
            "by": str(ctx.user.id),
            "at": utcnow().isoformat(),
        }
    case = svc.update("pension_case", case_id, {"overrides": overrides})
    svc.audit(
        "pension_case.override",
        "pension_case",
        case.id,
        {"key": body.key, "value": body.value, "reason": body.reason, "removed": body.value is None},
    )
    case = _store(ctx, case)
    ctx.commit()
    return _case_view(ctx, case)


def verify_case_action(ctx: WorkspaceContext, case_id):
    """Verify a pension case: maker-checker, approved pack, no calculation errors and no
    missing documents. Shared by the endpoint and the workflow hook; does not commit.
    ``ctx`` must already have passed the workflow gate (it holds ``workflow.decide``)."""
    ctx.require("pension.verify")
    svc = ctx.records
    case = svc.get("pension_case", case_id)
    if case.status == "verified":
        raise Forbidden("Already verified")
    if case.updated_by == ctx.user.id and ctx.membership.role != "owner":
        raise Forbidden("A pension case must be verified by someone other than the person who prepared it")
    result, _, rp = _compute(ctx, case)
    if rp.status != "approved":
        raise Forbidden("The rule pack of this case is no longer approved; recreate the case with a current pack")
    if not result["ok"]:
        raise ServiceError("Fix the calculation errors first", code="case_errors", details={"errors": result["errors"]})
    if result["missing_documents"]:
        raise ServiceError(
            "Documents are still missing", code="documents_missing", details={"missing": result["missing_documents"]}
        )
    case = svc.update(
        "pension_case",
        case_id,
        {
            "computed": {k: v for k, v in result.items() if k != "trace"},
            "calculation_trace": result["trace"],
            "status": "verified",
            "verified_by": str(ctx.user.id),
            "verified_at": utcnow().isoformat(),
        },
    )
    svc.audit("pension_case.verify", "pension_case", case.id, {"rule_pack": result["rule_pack"]})
    return case


@router.post("/cases/{case_id}/verify")
def verify_case(
    case_id: uuid.UUID,
    bypass_workflow: bool = False,
    bypass_reason: str | None = Query(None, max_length=1000),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    ctx.require("pension.verify")
    ctx.records.get("pension_case", case_id)
    dctx = gate.direct_decision(ctx, "pension_case", case_id, "verify", bypass_workflow, bypass_reason)
    case = verify_case_action(dctx, case_id)
    ctx.commit()
    return _case_view(ctx, case)


class ReopenIn(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)


@router.post("/cases/{case_id}/reopen")
def reopen_case(case_id: uuid.UUID, body: ReopenIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("pension.verify")
    svc = ctx.records
    case = svc.update(
        "pension_case", case_id, {"status": "draft", "verified_by": None, "verified_at": None}, unlock=True
    )
    svc.audit("pension_case.reopen", "pension_case", case.id, {"reason": body.reason})
    ctx.commit()
    return _case_view(ctx, case)


# ================================================================ calendar
@router.get("/calendar")
def calendar(
    months: int = Query(24, ge=1, le=120),
    start: dt.date | None = None,
    ctx: WorkspaceContext = Depends(workspace_context),
):
    """Employees retiring in the window, by month. Uses the stored retirement date or,
    when it is empty, the retirement rule of the approved pack in force."""
    ctx.require("pension.read")
    svc = ctx.records
    start = (start or dt.date.today()).replace(day=1)
    y, m = divmod(start.month - 1 + months, 12)
    end = dt.date(start.year + y, m + 1, 1) - dt.timedelta(days=1)
    rp = _effective_pack(ctx, None, start)
    pack = PackDefinition.model_validate(rp.definition) if rp else None
    cases = {
        c.employee_id: c
        for c in ctx.db.scalars(svc.query("pension_case").order_by(PensionCase.updated_at))  # latest wins
    }
    rows = []
    for e in ctx.db.scalars(svc.query("employee")):
        rdate, source = e.retirement_date, "record"
        if rdate is None and pack and pack.retirement_date_rule and e.date_of_birth:
            master = {"employee": svc.to_dict("employee", e), "service": {}, "case": {"retirement_type": "x"}}
            res = compute_case(pack, {}, {}, master, {}, custom_master=_custom_types(ctx))
            rdate, source = as_of(res.values.get(pack.retirement_date_rule)), "rule_pack"
        if rdate is None or not (start <= rdate <= end):
            continue
        c = cases.get(e.id)
        rows.append(
            {
                "employee_id": str(e.id),
                "employee_code": e.employee_code,
                "name_gu": e.name_gu,
                "name_en": e.name_en,
                "designation": e.designation,
                "retirement_date": rdate.isoformat(),
                "date_source": source,
                "case_id": str(c.id) if c else None,
                "case_status": c.status if c else None,
                "missing_documents": len(((c.computed or {}).get("missing_documents")) or []) if c else None,
            }
        )
    rows.sort(key=lambda r: r["retirement_date"])
    by_month: dict[str, list] = {}
    for r in rows:
        by_month.setdefault(r["retirement_date"][:7], []).append(r)
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "rule_pack": {"id": str(rp.id), "name_en": rp.name_en, "name_gu": rp.name_gu} if rp else None,
        "months": [{"month": k, "employees": v} for k, v in by_month.items()],
        "total": len(rows),
    }
