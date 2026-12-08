"""Leave: policies (data, approved before use), balances replayed from the policy,
applications with approval, posting to the service book, and the leave register."""

from __future__ import annotations

import datetime as dt
import json
import uuid
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError

from app.core.db import utcnow
from app.leave.ledger import Txn, balance, count_days, fmt, ledger
from app.leave.policy import LeaveType, PolicyDefinition
from app.models import Employee, LeaveAdjustment, LeaveApplication, LeavePolicy
from app.sync.service import WRITE_CHECKS, Forbidden, ServiceError
from app.workflow import gate

from .deps import WorkspaceContext, workspace_context

router = APIRouter(prefix="/leave", tags=["leave"])
SAMPLE = Path(__file__).resolve().parent.parent / "leave" / "packs" / "gujarat_leave_sample.json"
NOTICE_EN = (
    "Balances are calculated from the approved leave policy and the entries recorded here; "
    "verify with the leave account before issuing orders."
)
NOTICE_GU = "બાકી રજા મંજૂર રજા-નીતિ અને અહીં નોંધાયેલી વિગતો પરથી ગણેલ છે; હુકમ કરતાં પહેલાં રજા ખાતા સાથે ચકાસો."


def _def(definition: dict) -> PolicyDefinition:
    try:
        return PolicyDefinition.model_validate(definition)
    except ValidationError as exc:
        raise HTTPException(422, detail={"code": "invalid_leave_policy", "errors": exc.errors(include_url=False)})


def active_policy(ctx: WorkspaceContext, on: dt.date | None = None) -> LeavePolicy | None:
    on = on or dt.date.today()
    stmt = ctx.records.query("leave_policy").where(LeavePolicy.status == "approved", LeavePolicy.effective_from <= on)
    return ctx.db.scalars(stmt.order_by(LeavePolicy.effective_from.desc(), LeavePolicy.policy_version.desc())).first()


def _require_policy(ctx) -> tuple[LeavePolicy, PolicyDefinition]:
    p = active_policy(ctx)
    if p is None:
        raise ServiceError(
            "No approved leave policy. Import the sample under Leave → Policy and have it approved.",
            code="no_leave_policy",
        )
    return p, PolicyDefinition.model_validate(p.definition)


# ------------------------------------------------------------------ balances
def _service_start(emp: Employee) -> dt.date | None:
    return emp.joining_date or emp.appointment_date


def employee_ledgers(
    ctx: WorkspaceContext,
    emp: Employee,
    pol: PolicyDefinition,
    as_of: dt.date,
    extra: LeaveApplication | None = None,
) -> dict[str, list[dict]]:
    """Ledger rows for every balance-keeping type. ``extra`` is a not-yet-approved
    application to include (used to check the balance before approving)."""
    svc = ctx.records
    apps = ctx.db.scalars(
        svc.query("leave_application").where(
            LeaveApplication.employee_id == emp.id, LeaveApplication.status == "approved"
        )
    ).all()
    if extra is not None:
        apps = [a for a in apps if a.id != extra.id] + [extra]
    adjs = ctx.db.scalars(svc.query("leave_adjustment").where(LeaveAdjustment.employee_id == emp.id)).all()
    out = {}
    for t in pol.types:
        if not t.keeps_balance:
            continue
        txns = [Txn(a.on_date, a.kind, Decimal(a.days), a.reason, str(a.id)) for a in adjs if a.leave_type == t.key]
        for a in apps:
            try:
                at = pol.type(a.leave_type)
            except KeyError:
                continue
            if (at.debit_from or at.key) == t.key:
                days = Decimal(a.days) * (at.debit_factor if at.debit_from else Decimal(1))
                note = at.label_en if at.debit_from else ""
                txns.append(Txn(a.from_date, "debit", days, note, str(a.id)))
        reducing = [(a.from_date, a.to_date, Decimal(a.days)) for a in apps if a.leave_type in t.credit.reduce_by_types]
        out[t.key] = ledger(
            pol, t.key, service_start=_service_start(emp), as_of=as_of, txns=txns, reducing_leave=reducing
        )
    return out


def encashable_balance(ctx: WorkspaceContext, emp: Employee, as_of: dt.date | None = None) -> Decimal | None:
    """Earned-leave balance offered to the pension worksheet (None without a policy)."""
    p = active_policy(ctx)
    if p is None or not ctx.actor.can("leave.read"):
        return None
    pol = PolicyDefinition.model_validate(p.definition)
    led = employee_ledgers(ctx, emp, pol, as_of or dt.date.today())
    keys = [t.key for t in pol.types if t.encashable and t.key in led]
    return sum((balance(led[k]) for k in keys), Decimal(0)) if keys else None


def _view(ctx: WorkspaceContext, entity: str, obj) -> dict:
    """API view of an application/adjustment: days shown as entered (10, 2.5), not 10.0."""
    d = ctx.records.to_dict(entity, obj)
    if d.get("days") is not None:
        d["days"] = fmt(Decimal(d["days"]))
    return d


def _type_view(t: LeaveType) -> dict:
    return t.model_dump(mode="json") | {"keeps_balance": t.keeps_balance}


# ------------------------------------------------------------------ policies
class PolicyIn(BaseModel):
    key: str = Field(pattern="^[a-z][a-z0-9_]{0,62}$")
    name_en: str = Field(max_length=300)
    name_gu: str | None = Field(None, max_length=300)
    state: str = Field("GJ", max_length=10)
    effective_from: dt.date
    definition: dict


class PolicyPatch(BaseModel):
    name_en: str | None = Field(None, max_length=300)
    name_gu: str | None = Field(None, max_length=300)
    effective_from: dt.date | None = None
    definition: dict | None = None
    expected_version: int | None = None


@router.get("/policies")
def list_policies(ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    rows = ctx.db.scalars(svc.query("leave_policy").order_by(LeavePolicy.key, LeavePolicy.policy_version.desc()))
    return [svc.to_dict("leave_policy", p) for p in rows]


@router.get("/policies/{policy_id}")
def get_policy(policy_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    return ctx.records.to_dict("leave_policy", ctx.records.get("leave_policy", policy_id))


@router.post("/policies", status_code=201)
def create_policy(body: PolicyIn, ctx: WorkspaceContext = Depends(workspace_context)):
    _def(body.definition)
    p = ctx.records.create("leave_policy", {**body.model_dump(mode="json"), "status": "draft", "policy_version": 1})
    ctx.commit()
    return ctx.records.to_dict("leave_policy", p)


@router.post("/policies/import-sample", status_code=201)
def import_sample(ctx: WorkspaceContext = Depends(workspace_context)):
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    p = ctx.records.create("leave_policy", {**data, "status": "draft", "policy_version": 1})
    ctx.records.audit("leave_policy.import_sample", "leave_policy", p.id, {"key": data["key"]})
    ctx.commit()
    return ctx.records.to_dict("leave_policy", p)


@router.patch("/policies/{policy_id}")
def update_policy(policy_id: uuid.UUID, body: PolicyPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    fields = body.model_dump(mode="json", exclude_unset=True)
    expected = fields.pop("expected_version", None)
    if "definition" in fields:
        _def(fields["definition"])
    p = ctx.records.update("leave_policy", policy_id, fields, expected_version=expected)
    ctx.commit()
    return ctx.records.to_dict("leave_policy", p)


class NoteIn(BaseModel):
    note: str = Field(min_length=5, max_length=2000)


@router.post("/policies/{policy_id}/approve")
def approve_policy(policy_id: uuid.UUID, body: NoteIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("leave.policy.manage")
    svc = ctx.records
    p = svc.get("leave_policy", policy_id)
    if p.status != "draft":
        raise Forbidden(f"Only a draft can be approved (this policy is {p.status})")
    _def(p.definition)
    self_approved = p.updated_by == ctx.user.id
    if self_approved and ctx.membership.role != "owner":
        raise Forbidden("A leave policy must be approved by someone other than its last editor")
    p = svc.update(
        "leave_policy",
        policy_id,
        {
            "status": "approved",
            "approved_by": str(ctx.user.id),
            "approved_at": utcnow().isoformat(),
            "approval_note": body.note,
        },
    )
    svc.audit("leave_policy.approve", "leave_policy", p.id, {"self_approved": self_approved, "note": body.note})
    ctx.commit()
    return svc.to_dict("leave_policy", p)


@router.post("/policies/{policy_id}/new-version", status_code=201)
def new_version(policy_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    p = svc.get("leave_policy", policy_id)
    latest = ctx.db.scalars(
        svc.query("leave_policy").where(LeavePolicy.key == p.key).order_by(LeavePolicy.policy_version.desc())
    ).first()
    n = svc.create(
        "leave_policy",
        {
            "key": p.key,
            "policy_version": latest.policy_version + 1,
            "name_en": p.name_en,
            "name_gu": p.name_gu,
            "state": p.state,
            "effective_from": p.effective_from.isoformat(),
            "definition": p.definition,
            "status": "draft",
        },
    )
    ctx.commit()
    return svc.to_dict("leave_policy", n)


# ----------------------------------------------------------------- employee
@router.get("/employees/{employee_id}")
def employee_leave(
    employee_id: uuid.UUID, as_of: dt.date | None = None, ctx: WorkspaceContext = Depends(workspace_context)
):
    svc = ctx.records
    emp = svc.get("employee", employee_id)
    p, pol = _require_policy(ctx)
    as_of = as_of or dt.date.today()
    led = employee_ledgers(ctx, emp, pol, as_of)
    apps = ctx.db.scalars(
        svc.query("leave_application")
        .where(LeaveApplication.employee_id == emp.id)
        .order_by(LeaveApplication.from_date.desc())
    ).all()
    adjs = ctx.db.scalars(
        svc.query("leave_adjustment").where(LeaveAdjustment.employee_id == emp.id).order_by(LeaveAdjustment.on_date)
    ).all()
    return {
        "as_of": as_of.isoformat(),
        "service_start": _service_start(emp).isoformat() if _service_start(emp) else None,
        "policy": {"id": str(p.id), "name_en": p.name_en, "name_gu": p.name_gu, "version": p.policy_version},
        "types": [
            _type_view(t) | ({"balance": fmt(balance(led[t.key])), "ledger": led[t.key]} if t.key in led else {})
            for t in pol.types
        ],
        "applications": [_view(ctx, "leave_application", a) for a in apps],
        "adjustments": [_view(ctx, "leave_adjustment", a) for a in adjs],
        "notice_en": NOTICE_EN,
        "notice_gu": NOTICE_GU,
    }


class AdjustmentIn(BaseModel):
    employee_id: uuid.UUID
    leave_type: str
    kind: str = Field("adjustment", pattern="^(opening|adjustment)$")
    on_date: dt.date
    days: Decimal = Field(ge=-1000, le=1000)
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/adjustments", status_code=201)
def add_adjustment(body: AdjustmentIn, ctx: WorkspaceContext = Depends(workspace_context)):
    _, pol = _require_policy(ctx)
    try:
        t = pol.type(body.leave_type)
    except KeyError:
        raise ServiceError(f"Unknown leave type '{body.leave_type}'", code="unknown_leave_type") from None
    if not t.keeps_balance:
        raise ServiceError(f"'{t.label_en}' keeps no balance", code="no_balance")
    if body.kind == "opening" and body.days < 0:
        raise ServiceError("An opening balance cannot be negative", code="invalid_value")
    ctx.records.get("employee", body.employee_id)
    a = ctx.records.create("leave_adjustment", body.model_dump(mode="json"))
    ctx.commit()
    return _view(ctx, "leave_adjustment", a)


# -------------------------------------------------------------- applications
class ApplicationIn(BaseModel):
    employee_id: uuid.UUID
    leave_type: str
    from_date: dt.date
    to_date: dt.date
    days: Decimal | None = Field(None, gt=0, le=1000)  # default: counted from the dates
    reason: str | None = Field(None, max_length=2000)
    order_number: str | None = Field(None, max_length=100)


def _validate_application(ctx, emp: Employee, pol: PolicyDefinition, app: LeaveApplication) -> None:
    t = pol.type(app.leave_type)
    if t.max_days_per_application is not None and Decimal(app.days) > t.max_days_per_application:
        raise ServiceError(
            f"At most {t.max_days_per_application} days of {t.label_en} per application", code="too_many_days"
        )
    overlapping = ctx.db.scalars(
        ctx.records.query("leave_application").where(
            LeaveApplication.employee_id == emp.id,
            LeaveApplication.id != app.id,
            LeaveApplication.status.in_(("submitted", "approved")),
            LeaveApplication.from_date <= app.to_date,
            LeaveApplication.to_date >= app.from_date,
        )
    ).first()
    if overlapping:
        raise ServiceError(
            f"Overlaps leave from {overlapping.from_date:%d/%m/%Y} to {overlapping.to_date:%d/%m/%Y}",
            code="overlapping_leave",
        )
    key = t.debit_from or (t.key if t.keeps_balance else None)
    if key is None:
        return
    as_of = max(app.to_date, dt.date.today())
    rows = employee_ledgers(ctx, emp, pol, as_of, extra=app)[key]
    after = [r for r in rows if r["date"] >= app.from_date.isoformat()]
    low = min((Decimal(r["balance"]) for r in after), default=Decimal(0))
    if low < 0:
        before = [r for r in rows if r["date"] <= app.from_date.isoformat() and r.get("ref") != str(app.id)]
        available = Decimal(before[-1]["balance"]) if before else Decimal(0)
        raise ServiceError(
            f"Not enough {pol.type(key).label_en}: {fmt(available)} days available",
            code="insufficient_balance",
            details={"available": fmt(available), "leave_type": key},
        )


def _check_new_application(svc, spec, obj, values: dict) -> None:
    """Write check for leave applications created outside ``POST /leave/applications``
    (a sync push from an offline browser or desktop): the same type, day-count, overlap
    and balance checks apply, so an offline device cannot bypass them. The days must be
    given (the device may not have the policy to count them)."""
    if spec.name != "leave_application" or obj is not None:
        return
    ctx = SimpleNamespace(db=svc.s, records=svc)
    emp = svc.get("employee", values.get("employee_id"))
    _, pol = _require_policy(ctx)
    key = values.get("leave_type")
    try:
        t = pol.type(key)
    except KeyError:
        raise ServiceError(f"Unknown leave type '{key}'", code="unknown_leave_type") from None
    start, end, days = values.get("from_date"), values.get("to_date"), values.get("days")
    if start is None or end is None or days is None:
        raise ServiceError("from_date, to_date and days are required", code="invalid_days")
    try:
        counted = count_days(t, start, end)
    except ValueError as exc:
        raise ServiceError(str(exc), code="invalid_dates") from None
    days = Decimal(days)
    if days <= 0 or days > counted:
        raise ServiceError(f"{days} days does not fit the {counted} days in the period", code="invalid_days")
    if days % 1 and not (t.half_days and days * 2 % 1 == 0):
        raise ServiceError(f"{t.label_en} cannot be taken in part days", code="invalid_days")
    draft = LeaveApplication(
        id=uuid.uuid4(), employee_id=emp.id, leave_type=t.key, from_date=start, to_date=end, days=days
    )
    _validate_application(ctx, emp, pol, draft)


WRITE_CHECKS.append(_check_new_application)


@router.get("/applications")
def list_applications(
    status: str | None = Query(None, pattern="^(submitted|approved|rejected|cancelled)$"),
    employee_id: uuid.UUID | None = None,
    ctx: WorkspaceContext = Depends(workspace_context),
):
    svc = ctx.records
    stmt = svc.query("leave_application").order_by(LeaveApplication.from_date.desc())
    if status:
        stmt = stmt.where(LeaveApplication.status == status)
    if employee_id:
        stmt = stmt.where(LeaveApplication.employee_id == employee_id)
    out = []
    for a in ctx.db.scalars(stmt.limit(500)):
        emp = ctx.db.get(Employee, a.employee_id)
        out.append(
            _view(ctx, "leave_application", a)
            | {"employee_name_gu": emp.name_gu, "employee_name_en": emp.name_en, "employee_code": emp.employee_code}
        )
    return out


@router.post("/applications", status_code=201)
def apply(body: ApplicationIn, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    emp = svc.get("employee", body.employee_id)
    _, pol = _require_policy(ctx)
    try:
        t = pol.type(body.leave_type)
    except KeyError:
        raise ServiceError(f"Unknown leave type '{body.leave_type}'", code="unknown_leave_type") from None
    try:
        counted = count_days(t, body.from_date, body.to_date)
    except ValueError as exc:
        raise ServiceError(str(exc), code="invalid_dates") from None
    days = body.days if body.days is not None else counted
    if body.days is not None:
        if days > counted:
            raise ServiceError(f"{days} days is more than the {counted} days in the period", code="invalid_days")
        if days % 1 and not (t.half_days and days * 2 % 1 == 0):
            raise ServiceError(f"{t.label_en} cannot be taken in part days", code="invalid_days")
    draft = LeaveApplication(
        id=uuid.uuid4(), employee_id=emp.id, leave_type=t.key, from_date=body.from_date, to_date=body.to_date, days=days
    )
    _validate_application(ctx, emp, pol, draft)
    a = svc.create(
        "leave_application",
        {
            **body.model_dump(mode="json"),
            "days": str(days),
            "entered_by": str(ctx.user.id),
        },
        record_id=draft.id,
    )
    inst = gate.auto_start(ctx, "leave_application", a.id)
    ctx.commit()
    return _view(ctx, "leave_application", a) | ({"workflow_instance_id": str(inst.id)} if inst else {})


class DecisionIn(BaseModel):
    note: str | None = Field(None, max_length=2000)
    order_number: str | None = Field(None, max_length=100)


def approve_application(ctx: WorkspaceContext, app_id, note: str | None = None, order_number: str | None = None):
    """Approve a submitted application: balance check, service-book posting, decision.
    Shared by the direct endpoint and the workflow completion hook; does not commit.
    ``ctx`` must already have passed the workflow gate (it holds ``workflow.decide``)."""
    ctx.require("leave.approve")
    svc = ctx.records
    a = svc.get("leave_application", app_id)
    if a.status != "submitted":
        raise Forbidden(f"Only a submitted application can be approved (this one is {a.status})")
    if a.entered_by == ctx.user.id and ctx.membership.role not in ("owner", "headmaster"):
        raise Forbidden("Leave must be approved by someone other than the person who entered it")
    emp = svc.get("employee", a.employee_id)
    _, pol = _require_policy(ctx)
    _validate_application(ctx, emp, pol, a)
    t = pol.type(a.leave_type)
    now = utcnow().isoformat()
    order = order_number or a.order_number
    event_id = None
    if t.posts_to_service_book:
        details = {"leave_type": t.key, "leave_label_gu": t.label_gu, "days": str(a.days), "application_id": str(a.id)}
        if not t.qualifying_for_pension:
            details["qualifying"] = False
        ev = svc.create(
            "service_event",
            {
                "employee_id": str(a.employee_id),
                "event_type": "leave",
                "effective_date": a.from_date.isoformat(),
                "end_date": a.to_date.isoformat(),
                "order_number": order,
                "remarks": f"{t.label_gu or t.label_en} — {a.days}",
                "details": details,
                "entered_by": str(ctx.user.id),
                "status": "approved",
                "approved_by": str(ctx.user.id),
                "approved_at": now,
            },
        )
        event_id = str(ev.id)
    a = svc.update(
        "leave_application",
        app_id,
        {
            "status": "approved",
            "decided_by": str(ctx.user.id),
            "decided_at": now,
            "decision_note": note,
            "order_number": order,
            "service_event_id": event_id,
        },
    )
    svc.audit("leave.approve", "leave_application", a.id, {"days": str(a.days), "type": a.leave_type})
    return a


def reject_application(ctx: WorkspaceContext, app_id, note: str | None):
    """Reject a submitted application (shared by the endpoint and the workflow hook)."""
    ctx.require("leave.approve")
    svc = ctx.records
    a = svc.get("leave_application", app_id)
    if a.status != "submitted":
        raise Forbidden(f"Only a submitted application can be rejected (this one is {a.status})")
    a = svc.update(
        "leave_application",
        app_id,
        {
            "status": "rejected",
            "decided_by": str(ctx.user.id),
            "decided_at": utcnow().isoformat(),
            "decision_note": note,
        },
    )
    svc.audit("leave.reject", "leave_application", a.id, {"note": note})
    return a


@router.post("/applications/{app_id}/approve")
def approve(
    app_id: uuid.UUID,
    body: DecisionIn,
    bypass_workflow: bool = False,
    bypass_reason: str | None = Query(None, max_length=1000),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    ctx.require("leave.approve")
    ctx.records.get("leave_application", app_id)
    dctx = gate.direct_decision(ctx, "leave_application", app_id, "approve", bypass_workflow, bypass_reason)
    a = approve_application(dctx, app_id, body.note, body.order_number)
    ctx.commit()
    return _view(ctx, "leave_application", a)


class ReasonIn(BaseModel):
    note: str = Field(min_length=3, max_length=2000)


@router.post("/applications/{app_id}/reject")
def reject(
    app_id: uuid.UUID,
    body: ReasonIn,
    bypass_workflow: bool = False,
    bypass_reason: str | None = Query(None, max_length=1000),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    ctx.require("leave.approve")
    ctx.records.get("leave_application", app_id)
    dctx = gate.direct_decision(ctx, "leave_application", app_id, "reject", bypass_workflow, bypass_reason)
    a = reject_application(dctx, app_id, body.note)
    ctx.commit()
    return _view(ctx, "leave_application", a)


@router.post("/applications/{app_id}/cancel")
def cancel(app_id: uuid.UUID, body: ReasonIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Cancel approved leave: the balance is restored and the service-book entry is marked cancelled."""
    ctx.require("leave.approve")
    svc = ctx.records
    a = svc.get("leave_application", app_id)
    if a.status != "approved":
        raise Forbidden("Only approved leave can be cancelled")
    if a.service_event_id:
        svc.update("service_event", a.service_event_id, {"status": "cancelled", "remarks": f"Cancelled: {body.note}"})
    a = svc.update(
        "leave_application",
        app_id,
        {
            "status": "cancelled",
            "decision_note": body.note,
            "decided_by": str(ctx.user.id),
            "decided_at": utcnow().isoformat(),
        },
        unlock=True,
    )
    svc.audit("leave.cancel", "leave_application", a.id, {"note": body.note})
    ctx.commit()
    return _view(ctx, "leave_application", a)


# ------------------------------------------------------------------ register
@router.get("/register")
def register(year: int = Query(ge=1950, le=2100), ctx: WorkspaceContext = Depends(workspace_context)):
    """Leave register for a calendar year: opening, credited, availed, lapsed, adjusted, closing."""
    ctx.require("leave.read")
    svc = ctx.records
    p, pol = _require_policy(ctx)
    start, end = dt.date(year, 1, 1), dt.date(year, 12, 31)
    as_of = min(end, max(dt.date.today(), start))
    types = [t for t in pol.types if t.keeps_balance]
    rows = []
    for emp in ctx.db.scalars(svc.query("employee").order_by(Employee.name_en)):
        led = employee_ledgers(ctx, emp, pol, as_of)
        sums = {}
        for t in types:
            r = led[t.key]
            before = [x for x in r if x["date"] < start.isoformat()]
            within = [x for x in r if start.isoformat() <= x["date"] <= as_of.isoformat()]

            def total(kinds, within=within):
                return fmt(sum((Decimal(x["days"]) for x in within if x["kind"] in kinds), Decimal(0)))

            sums[t.key] = {
                "opening": before[-1]["balance"] if before else "0",
                "credited": total({"credit"}),
                "availed": fmt(-Decimal(total({"debit"}))),
                "lapsed": fmt(-Decimal(total({"lapse"}))),
                "adjusted": total({"opening", "adjustment"}),
                "closing": r[-1]["balance"] if r else "0",
            }
        taken = ctx.db.scalars(
            svc.query("leave_application").where(
                LeaveApplication.employee_id == emp.id,
                LeaveApplication.status == "approved",
                LeaveApplication.from_date <= end,
                LeaveApplication.to_date >= start,
            )
        ).all()
        no_balance = {}
        for a in taken:
            t = pol.type(a.leave_type) if a.leave_type in {x.key for x in pol.types} else None
            if t and not t.keeps_balance and not t.debit_from:
                no_balance[t.key] = fmt(Decimal(no_balance.get(t.key, "0")) + Decimal(a.days))
        rows.append(
            {
                "employee_id": str(emp.id),
                "employee_code": emp.employee_code,
                "name_gu": emp.name_gu,
                "name_en": emp.name_en,
                "balances": sums,
                "other_leave": no_balance,
            }
        )
    return {
        "year": year,
        "as_of": as_of.isoformat(),
        "policy": {"id": str(p.id), "name_en": p.name_en, "name_gu": p.name_gu},
        "types": [_type_view(t) for t in pol.types],
        "rows": rows,
        "notice_en": NOTICE_EN,
        "notice_gu": NOTICE_GU,
    }
