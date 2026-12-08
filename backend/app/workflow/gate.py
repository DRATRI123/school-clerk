"""Per-workspace switch between direct approval and approval through a workflow.

When an *approved* workflow definition exists for an entity type (leave application,
service-book entry, pension case) in the workspace:

* the direct approve/reject/verify endpoints refuse with 409 ``workflow_required``;
  an owner may still decide directly with ``bypass_workflow=true`` and a written
  ``bypass_reason`` (audited, and any open workflow on the record is withdrawn);
* creating/submitting such a record starts the workflow automatically;
* the decision fields cannot be set by a plain edit or a sync push either: only the
  shared domain actions (called by the endpoints and the completion hooks) carry the
  internal ``workflow.decide`` permission that lets the write through.

Without an approved definition everything behaves exactly as before.
"""

from __future__ import annotations

import uuid
from dataclasses import replace

from sqlalchemy import select

from app.models import WorkflowDefinition, WorkflowInstance, WorkflowTask
from app.sync.service import WRITE_CHECKS, Forbidden, ServiceError, VersionConflict

# Internal permission (no role holds it) granted only inside the domain decision actions.
DECIDE_PERMISSION = "workflow.decide"

# entity -> (field, values that mean "decided")
DECISION_FIELDS: dict[str, tuple[str, frozenset[str]]] = {
    "leave_application": ("status", frozenset({"approved", "rejected"})),
    "service_event": ("status", frozenset({"approved", "rejected"})),
    "pension_case": ("status", frozenset({"verified"})),
}


class WorkflowRequired(VersionConflict):
    code = "workflow_required"


def workflow_required(db, entity: str) -> bool:
    """True when the current workspace has an approved workflow for ``entity``.
    (The session is scoped to the workspace, so this never sees other tenants.)"""
    if entity not in DECISION_FIELDS:
        return False
    stmt = select(WorkflowDefinition.id).where(
        WorkflowDefinition.entity == entity,
        WorkflowDefinition.status == "approved",
        WorkflowDefinition.deleted_at.is_(None),
    )
    return db.scalars(stmt.limit(1)).first() is not None


def with_permissions(ctx, *perms: str):
    """A copy of the request context whose actor also holds ``perms``."""
    actor = replace(ctx.actor, permissions=ctx.actor.permissions | set(perms))
    return replace(ctx, actor=actor)


def active_instance(db, entity: str, record_id) -> WorkflowInstance | None:
    return db.scalars(
        select(WorkflowInstance)
        .where(
            WorkflowInstance.entity == entity,
            WorkflowInstance.record_id == record_id,
            WorkflowInstance.status.in_(("in_progress", "returned")),
            WorkflowInstance.deleted_at.is_(None),
        )
        .order_by(WorkflowInstance.created_at.desc())
    ).first()


def direct_decision(ctx, entity: str, record_id, action: str, bypass: bool = False, reason: str | None = None):
    """Gate for a direct approve/reject/verify endpoint. Returns the context to run the
    domain action with (holding ``workflow.decide``), or raises 409 workflow_required."""
    if not workflow_required(ctx.db, entity):
        return with_permissions(ctx, DECIDE_PERMISSION)
    inst = active_instance(ctx.db, entity, record_id)
    details = {"entity": entity, "instance_id": str(inst.id) if inst else None}
    if not bypass:
        raise WorkflowRequired(
            "An approved workflow applies to these records: decide through the workflow task",
            details=details,
        )
    if ctx.membership.role != "owner":
        raise Forbidden("Only the owner may decide without the workflow", code="bypass_owner_only")
    reason = " ".join((reason or "").split())
    if len(reason) < 5:
        exc = ServiceError("Give a reason (at least 5 characters) for deciding without the workflow")
        exc.code, exc.status = "bypass_reason_required", 422
        raise exc
    from . import engine

    if inst is not None:
        engine.cancel(ctx, inst.id, f"Decided directly by the owner ({action}) without the workflow: {reason}")
    ctx.records.audit(
        "workflow.bypass",
        entity,
        record_id,
        {"action": action, "instance_id": details["instance_id"], "reason": reason},
    )
    return with_permissions(ctx, DECIDE_PERMISSION)


def auto_start(ctx, entity: str, record_id) -> WorkflowInstance | None:
    """Start the workflow for a newly created/submitted record when one is required."""
    if not workflow_required(ctx.db, entity) or active_instance(ctx.db, entity, record_id) is not None:
        return None
    from . import engine

    return engine.start(with_permissions(ctx, "workflow.act"), entity, uuid.UUID(str(record_id)))


def record_status(ctx, entity: str, record_ids: list | None = None) -> dict:
    """Latest workflow instance per record, with the open task (for record pages)."""
    stmt = ctx.records.query("workflow_instance").where(WorkflowInstance.entity == entity)
    if record_ids:
        stmt = stmt.where(WorkflowInstance.record_id.in_(record_ids))
    out: dict[str, dict] = {}
    for inst in ctx.db.scalars(stmt.order_by(WorkflowInstance.created_at.desc()).limit(2000)):
        key = str(inst.record_id)
        if key in out:
            continue
        task = ctx.db.scalars(
            select(WorkflowTask)
            .where(
                WorkflowTask.instance_id == inst.id, WorkflowTask.status == "open", WorkflowTask.deleted_at.is_(None)
            )
            .order_by(WorkflowTask.created_at.desc())
        ).first()
        out[key] = {
            "instance_id": str(inst.id),
            "status": inst.status,
            "definition_key": inst.definition_key,
            "task_id": str(task.id) if task else None,
            "step_key": task.step_key if task else None,
            "step_name_en": task.name_en if task else None,
            "step_name_gu": task.name_gu if task else None,
            "assigned_role": task.assigned_role if task else None,
        }
    return {"entity": entity, "required": workflow_required(ctx.db, entity), "records": out}


def _guard(svc, spec, obj, values: dict) -> None:
    rule = DECISION_FIELDS.get(spec.name)
    if rule is None:
        return
    field, decided = rule
    if values.get(field) not in decided or svc.actor.can(DECIDE_PERMISSION):
        return
    if workflow_required(svc.s, spec.name):
        raise WorkflowRequired(
            f"'{field}' of this {spec.name.replace('_', ' ')} is decided through the workflow",
            details={"entity": spec.name},
        )


WRITE_CHECKS.append(_guard)

__all__ = [
    "DECIDE_PERMISSION",
    "WorkflowRequired",
    "auto_start",
    "direct_decision",
    "record_status",
    "with_permissions",
    "workflow_required",
]
