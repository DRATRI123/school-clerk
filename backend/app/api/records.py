"""Generic CRUD for synchronised entities, plus employee search and service book."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, or_, select

from app.core.db import utcnow
from app.models import Employee, RecordRevision, ServiceEvent
from app.sync.registry import ENTITIES, reveal
from app.sync.service import Forbidden
from app.workflow import gate

from .deps import WorkspaceContext, workspace_context

router = APIRouter(tags=["records"])

PATHS = {
    "schools": "school",
    "employees": "employee",
    "service-events": "service_event",
    "custom-fields": "custom_field",
    "form-definitions": "form_definition",
    "form-submissions": "form_submission",
    "formula-definitions": "formula_definition",
    "document-templates": "document_template",
}


class CreateIn(BaseModel):
    id: uuid.UUID | None = None  # client-generated ids are accepted (offline-first)
    fields: dict


class UpdateIn(BaseModel):
    fields: dict
    expected_version: int | None = None


def _submitted(ctx: WorkspaceContext, entity: str, obj) -> None:
    """A service-book entry saved as submitted starts the workflow when one is required."""
    if entity == "service_event" and obj.status == "submitted":
        gate.auto_start(ctx, entity, obj.id)


def _entity(path: str) -> str:
    entity = PATHS.get(path)
    if entity is None:
        raise HTTPException(404, "Unknown collection")
    return entity


@router.get("/{collection}")
def list_records(
    collection: str,
    ctx: WorkspaceContext = Depends(workspace_context),
    q: str | None = Query(None, max_length=100),
    employee_id: uuid.UUID | None = None,
    school_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    entity = _entity(collection)
    svc = ctx.records
    stmt = svc.query(entity)
    model = ENTITIES[entity].model
    if q and model is Employee:
        like = f"%{q}%"
        stmt = stmt.where(
            or_(
                Employee.name_en.ilike(like),
                Employee.name_gu.ilike(like),
                Employee.employee_code.ilike(like),
                Employee.designation.ilike(like),
            )
        )
    if employee_id and hasattr(model, "employee_id"):
        stmt = stmt.where(model.employee_id == employee_id)
    if school_id and hasattr(model, "school_id"):
        stmt = stmt.where(model.school_id == school_id)
    total = ctx.db.scalar(select(func.count()).select_from(stmt.subquery()))
    order = model.effective_date if model is ServiceEvent else model.updated_at.desc()
    rows = ctx.db.scalars(stmt.order_by(order).limit(limit).offset(offset)).all()
    return {"total": total, "items": [svc.to_dict(entity, r) for r in rows]}


@router.get("/{collection}/{record_id}")
def get_record(collection: str, record_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    entity = _entity(collection)
    svc = ctx.records
    return svc.to_dict(entity, svc.get(entity, record_id))


@router.post("/{collection}", status_code=201)
def create_record(collection: str, body: CreateIn, ctx: WorkspaceContext = Depends(workspace_context)):
    entity = _entity(collection)
    svc = ctx.records
    obj = svc.create(entity, body.fields, record_id=body.id)
    _submitted(ctx, entity, obj)
    ctx.commit()
    return svc.to_dict(entity, obj)


@router.patch("/{collection}/{record_id}")
def update_record(
    collection: str, record_id: uuid.UUID, body: UpdateIn, ctx: WorkspaceContext = Depends(workspace_context)
):
    entity = _entity(collection)
    svc = ctx.records
    obj = svc.update(entity, record_id, body.fields, expected_version=body.expected_version)
    _submitted(ctx, entity, obj)
    ctx.commit()
    return svc.to_dict(entity, obj)


@router.delete("/{collection}/{record_id}", status_code=204)
def delete_record(
    collection: str,
    record_id: uuid.UUID,
    expected_version: int | None = None,
    ctx: WorkspaceContext = Depends(workspace_context),
):
    entity = _entity(collection)
    ctx.records.delete(entity, record_id, expected_version=expected_version)
    ctx.commit()


@router.get("/{collection}/{record_id}/history")
def record_history(collection: str, record_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    entity = _entity(collection)
    svc = ctx.records
    svc.get(entity, record_id, include_deleted=True)  # permission + existence check
    spec = ENTITIES[entity]
    sens = ctx.actor.can(spec.sensitive_read)
    revs = ctx.db.scalars(
        select(RecordRevision)
        .where(RecordRevision.entity == entity, RecordRevision.record_id == record_id)
        .order_by(RecordRevision.created_at)
    ).all()
    return [
        {
            "version": r.version,
            "op": r.op,
            "changed_fields": r.changed_fields,
            "source": r.source,
            "actor_id": str(r.actor_id) if r.actor_id else None,
            "device_id": r.device_id,
            "created_at": r.created_at.isoformat(),
            "data": reveal(spec, r.data, include_sensitive=sens),
        }
        for r in revs
    ]


def approve_service_event_action(ctx: WorkspaceContext, record_id):
    """Approve a service-book entry (shared by the endpoint and the workflow hook; no commit).
    ``ctx`` must already have passed the workflow gate (it holds ``workflow.decide``)."""
    ctx.require("service.approve")
    svc = ctx.records
    ev = svc.get("service_event", record_id)
    if ev.entered_by == ctx.user.id and ctx.membership.role not in ("owner", "headmaster"):
        raise Forbidden("Entries must be approved by someone other than the person who entered them")
    return svc.update(
        "service_event",
        record_id,
        {"status": "approved", "approved_by": str(ctx.user.id), "approved_at": utcnow().isoformat()},
    )


@router.post("/service-events/{record_id}/approve")
def approve_service_event(
    record_id: uuid.UUID,
    bypass_workflow: bool = False,
    bypass_reason: str | None = Query(None, max_length=1000),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    ctx.require("service.approve")
    ctx.records.get("service_event", record_id)
    dctx = gate.direct_decision(ctx, "service_event", record_id, "approve", bypass_workflow, bypass_reason)
    obj = approve_service_event_action(dctx, record_id)
    ctx.commit()
    data = ctx.records.to_dict("service_event", obj)
    # Pay changes are never posted to the employee master here; offer the explicit, audited action.
    if obj.event_type in ("increment", "promotion", "pay_fixation") and (obj.details or {}).get("pay_after"):
        data["apply_to_master"] = {
            "available": not (obj.details or {}).get("applied_to_master"),
            "path": f"/salary/service-events/{obj.id}/apply-to-master",
            "permission": "employee.financial.write",
        }
    return data


@router.get("/employees/{record_id}/service-book")
def service_book(record_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    emp = svc.get("employee", record_id)
    events = ctx.db.scalars(
        svc.query("service_event")
        .where(ServiceEvent.employee_id == emp.id)
        .order_by(ServiceEvent.effective_date, ServiceEvent.created_at)
    ).all()
    return {"employee": svc.to_dict("employee", emp), "events": [svc.to_dict("service_event", e) for e in events]}
