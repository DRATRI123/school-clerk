"""DPDP Act (India) data-principal requests about an employee or a student.

received → in_progress → completed | refused (with a reason), with an SLA date from the
rule pack. "access" produces a download of the person's records; "erasure" is proposed
(plan: fields to erase, records retained and their legal basis), then approved by a
second person, which pseudonymises the personal fields that need not be retained.
Every step is audited (field names only, never values)."""

from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.core.db import utcnow
from app.dpdp import service as dpdp
from app.files.validation import content_disposition
from app.models import DataRequest
from app.sync.service import Forbidden, NotFound, ServiceError
from app.workflow.gate import with_permissions

from .deps import WorkspaceContext, workspace_context

router = APIRouter(prefix="/dpdp", tags=["DPDP requests"])
ENGINE = "data.requests.engine"  # internal: status, dates and approvals change only here


def _error(status: int, code: str, message: str, details: dict | None = None) -> ServiceError:
    exc = ServiceError(message, code=code, details=details)
    exc.status = status
    return exc


def _engine(ctx: WorkspaceContext, *extra: str):
    return with_permissions(ctx, ENGINE, *extra).records


def _subject(ctx: WorkspaceContext, req: DataRequest):
    """The person the request is about, if this user may see them (school scope)."""
    return ctx.records.get(req.subject_entity, req.subject_id, include_deleted=True)


def _get(ctx: WorkspaceContext, req_id: uuid.UUID) -> DataRequest:
    req = ctx.records.get("data_request", req_id)
    try:
        _subject(ctx, req)
    except (NotFound, Forbidden) as exc:
        raise NotFound("data_request not found") from exc
    return req


def _view(ctx: WorkspaceContext, req: DataRequest) -> dict:
    d = ctx.records.to_dict("data_request", req)
    try:
        subj = _subject(ctx, req)
        d["subject_name"] = subj.name_gu or subj.name_en
        d["subject_name_en"] = subj.name_en
    except (NotFound, Forbidden):
        d["subject_name"] = d["subject_name_en"] = None
    open_ = req.status in ("received", "in_progress")
    d["overdue"] = bool(open_ and req.sla_due_on and req.sla_due_on < dt.date.today())
    return d


@router.get("/rules")
def get_rules(ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("data.requests")
    return {**dpdp.rules(), "notice_en": dpdp.NOTICE_EN, "notice_gu": dpdp.NOTICE_GU}


@router.get("/requests")
def list_requests(
    status: str | None = Query(None, pattern="^(received|in_progress|completed|refused)$"),
    request_type: str | None = Query(None, pattern="^(access|correction|erasure)$"),
    subject_id: uuid.UUID | None = None,
    ctx: WorkspaceContext = Depends(workspace_context),
):
    stmt = ctx.records.query("data_request")
    if status:
        stmt = stmt.where(DataRequest.status == status)
    if request_type:
        stmt = stmt.where(DataRequest.request_type == request_type)
    if subject_id:
        stmt = stmt.where(DataRequest.subject_id == subject_id)
    out = []
    for req in ctx.db.scalars(stmt.order_by(DataRequest.received_on.desc(), DataRequest.created_at.desc())):
        v = _view(ctx, req)
        if v["subject_name_en"] is not None:  # hidden subject (other school): hidden request
            out.append(v)
    return {"requests": out, "notice_en": dpdp.NOTICE_EN, "notice_gu": dpdp.NOTICE_GU}


class RequestIn(BaseModel):
    subject_entity: str = Field(pattern="^(employee|student)$")
    subject_id: uuid.UUID
    request_type: str = Field(pattern="^(access|correction|erasure)$")
    requester_name: str | None = Field(None, max_length=200)
    requester_relation: str | None = Field(None, max_length=50)
    received_via: str | None = Field(None, max_length=50)
    received_on: dt.date | None = None
    details: str | None = Field(None, max_length=5000)


@router.post("/requests", status_code=201)
def create_request(body: RequestIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("data.requests")
    ctx.records.get(body.subject_entity, body.subject_id)  # exists and is visible to this user
    received = body.received_on or dt.date.today()
    if received > dt.date.today():
        raise _error(422, "invalid_value", "received_on cannot be in the future")
    svc = _engine(ctx)
    req = svc.create(
        "data_request",
        {
            **body.model_dump(mode="json", exclude={"received_on"}),
            "received_on": received.isoformat(),
            "sla_due_on": dpdp.sla_due(body.request_type, received).isoformat(),
            "rules_version": dpdp.rules()["version"],
            "status": "received",
        },
    )
    svc.audit(
        "dpdp.request_received", "data_request", req.id, {"type": req.request_type, "subject": req.subject_entity}
    )
    ctx.commit()
    return _view(ctx, req)


@router.get("/requests/{req_id}")
def get_request(req_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    return _view(ctx, _get(ctx, req_id))


def _transition(ctx: WorkspaceContext, req: DataRequest, allowed: tuple[str, ...], fields: dict, action: str, details):
    if req.status not in allowed:
        raise _error(409, "invalid_status", f"This request is {req.status}; cannot {action.split('.')[-1]} it")
    svc = _engine(ctx)
    req = svc.update("data_request", req.id, fields)
    svc.audit(action, "data_request", req.id, details)
    ctx.commit()
    return _view(ctx, req)


@router.post("/requests/{req_id}/start")
def start(req_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    req = _get(ctx, req_id)
    return _transition(
        ctx,
        req,
        ("received",),
        {"status": "in_progress", "handled_by": str(ctx.user.id), "started_at": utcnow().isoformat()},
        "dpdp.request_started",
        {},
    )


class NoteIn(BaseModel):
    note: str = Field(min_length=5, max_length=5000)


@router.post("/requests/{req_id}/complete")
def complete(req_id: uuid.UUID, body: NoteIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Close an access or correction request (corrections are made in the normal screens)."""
    req = _get(ctx, req_id)
    if req.request_type == "erasure":
        raise _error(409, "erasure_needs_approval", "An erasure is completed by approving its erasure plan")
    return _transition(
        ctx,
        req,
        ("in_progress",),
        {"status": "completed", "completed_at": utcnow().isoformat(), "resolution_note": body.note},
        "dpdp.request_completed",
        {"note": body.note},
    )


@router.post("/requests/{req_id}/refuse")
def refuse(req_id: uuid.UUID, body: NoteIn, ctx: WorkspaceContext = Depends(workspace_context)):
    req = _get(ctx, req_id)
    return _transition(
        ctx,
        req,
        ("received", "in_progress"),
        {"status": "refused", "completed_at": utcnow().isoformat(), "refusal_reason": body.note},
        "dpdp.request_refused",
        {"reason": body.note},
    )


@router.get("/requests/{req_id}/access-export")
def access_export(req_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    """The person's records as a ZIP, for an access request being handled or completed."""
    ctx.require("data.export")
    req = _get(ctx, req_id)
    if req.request_type != "access" or req.status not in ("in_progress", "completed"):
        raise _error(409, "invalid_status", "Only an access request that is in progress or completed has a package")
    subj = _subject(ctx, req)
    data = dpdp.access_package(ctx.records, ctx.settings, req.subject_entity, subj, _view(ctx, req))
    ctx.records.audit("dpdp.access_export", "data_request", req.id, {"bytes": len(data)})
    ctx.commit()
    return Response(
        data,
        media_type="application/zip",
        headers={
            "Content-Disposition": content_disposition("attachment", f"dpdp-access-{str(req.id)[:8]}.zip"),
            "Cache-Control": "no-store",
        },
    )


@router.post("/requests/{req_id}/erasure/propose")
def propose_erasure(req_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    """Work out what can be erased. When everything left must be retained, the request is
    refused with the retention basis; otherwise the plan waits for a second person."""
    req = _get(ctx, req_id)
    if req.request_type != "erasure":
        raise _error(409, "not_erasure", "Only an erasure request has an erasure plan")
    if req.status != "in_progress":
        raise _error(409, "invalid_status", "Start handling the request before proposing the erasure")
    subj = _subject(ctx, req)
    plan = dpdp.erasure_plan(ctx.records, req.subject_entity, subj)
    svc = _engine(ctx)
    if not plan["erase"]:
        reason = dpdp.refusal_text(plan)
        req = svc.update(
            "data_request",
            req.id,
            {"status": "refused", "refusal_reason": reason, "completed_at": utcnow().isoformat(), "erasure_plan": plan},
        )
        svc.audit("dpdp.erasure_refused", "data_request", req.id, {"retained": [r["entity"] for r in plan["retained"]]})
    else:
        req = svc.update(
            "data_request",
            req.id,
            {
                "erasure_plan": plan,
                "erasure_proposed_by": str(ctx.user.id),
                "erasure_proposed_at": utcnow().isoformat(),
                "erasure_approved_by": None,
                "erasure_approved_at": None,
            },
        )
        svc.audit(
            "dpdp.erasure_proposed",
            "data_request",
            req.id,
            {"fields": [e["field"] for e in plan["erase"]], "retained": [r["entity"] for r in plan["retained"]]},
        )
    ctx.commit()
    return _view(ctx, req)


@router.post("/requests/{req_id}/erasure/approve")
def approve_erasure(req_id: uuid.UUID, body: NoteIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Second-person approval, then the erasure runs. Only fields that were in the approved
    plan *and* are still erasable now are touched."""
    req = _get(ctx, req_id)
    if req.request_type != "erasure" or req.status != "in_progress" or not req.erasure_plan:
        raise _error(409, "no_erasure_plan", "Propose the erasure first")
    if req.erasure_proposed_by == ctx.user.id:
        raise Forbidden("An erasure must be approved by someone other than the person who proposed it")
    subj = _subject(ctx, req)
    current = dpdp.erasure_plan(ctx.records, req.subject_entity, subj)
    approved = {e["field"] for e in req.erasure_plan.get("erase", [])}
    fields = [e for e in current["erase"] if e["field"] in approved]
    svc = _engine(ctx, *dpdp.ERASURE_PERMISSIONS)
    result = (
        dpdp.execute_erasure(svc, ctx.settings.secret_key, req.subject_entity, subj, fields)
        if fields
        else {"erased_fields": [], "history_versions_scrubbed": 0}
    )
    outcome = {
        "erased_fields": result["erased_fields"],
        "kept_fields": current["kept_fields"],
        "retained": current["retained"],
        "review_manually": current["review_manually"],
        "history_versions_scrubbed": result["history_versions_scrubbed"],
        "rules_version": current["rules_version"],
    }
    req = svc.update(
        "data_request",
        req.id,
        {
            "status": "completed",
            "erasure_approved_by": str(ctx.user.id),
            "erasure_approved_at": utcnow().isoformat(),
            "completed_at": utcnow().isoformat(),
            "resolution_note": body.note,
            "outcome": outcome,
        },
    )
    svc.audit(
        "dpdp.erasure_executed",
        req.subject_entity,
        req.subject_id,
        {"request_id": str(req.id), "fields": outcome["erased_fields"], "note": body.note},
    )
    ctx.commit()
    return _view(ctx, req)
