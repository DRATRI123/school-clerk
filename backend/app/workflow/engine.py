"""Workflow engine: start an instance, open the next applicable step, act on tasks.

Instances, tasks and notifications are written through ``RecordService`` (revision
history, change feed, audit) with an engine actor: the acting user's identity and
permissions plus the internal ``workflow.engine`` permission, which no role holds.
So these rows change only after the checks in this module, never through a plain
edit or a sync push.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import replace

from sqlalchemy import select

from app.core.db import utcnow
from app.formula import FormulaError, evaluate
from app.formula.values import as_bool
from app.models import Membership, WorkflowDefinition, WorkflowInstance, WorkflowTask
from app.sync.registry import ENTITIES, ENTITY_PERMISSIONS, from_json, to_json
from app.sync.service import Forbidden, RecordService, ServiceError, VersionConflict

from .definition import StepDef, WorkflowDef
from .notify import Message, dispatch
from .targets import Decision, WorkflowTarget, get_target, school_of

ENGINE_PERMISSION = "workflow.engine"
DECISIONS = ("approve", "reject")
OPEN_STATES = ("in_progress", "returned")


class ConditionError(ServiceError):
    status = 422
    code = "condition_error"


def engine_records(ctx) -> RecordService:
    actor = replace(ctx.actor, permissions=ctx.actor.permissions | {ENGINE_PERMISSION})
    return RecordService(ctx.db, actor, ctx.settings.deployment_mode)


def today() -> dt.date:
    return dt.date.today()


def is_overdue(task: WorkflowTask, on: dt.date | None = None) -> bool:
    return task.status == "open" and task.due_date is not None and task.due_date < (on or today())


def target_for(entity: str) -> WorkflowTarget:
    t = get_target(entity)
    if t is None:
        raise ServiceError(f"Records of type '{entity}' cannot go through a workflow", code="unknown_workflow_entity")
    return t


# ----------------------------------------------------------------- steps
def step_applies(step: StepDef, facts: dict) -> bool:
    if not step.condition:
        return True
    try:
        return as_bool(evaluate(step.condition, facts), "step condition")
    except FormulaError as exc:
        raise ConditionError(
            f"Condition of step '{step.name_en}' could not be evaluated: {exc}",
            details={"step": step.key, "condition": step.condition, "error": exc.to_dict()},
        ) from exc


def next_step(defn: WorkflowDef, facts: dict, after: int) -> int | None:
    for i in range(after + 1, len(defn.steps)):
        if step_applies(defn.steps[i], facts):
            return i
    return None


def load_definition(ctx, entity: str, key: str | None) -> WorkflowDefinition:
    stmt = ctx.records.query("workflow_definition").where(
        WorkflowDefinition.entity == entity, WorkflowDefinition.status == "approved"
    )
    if key:
        stmt = stmt.where(WorkflowDefinition.key == key)
    rows = ctx.db.scalars(stmt.order_by(WorkflowDefinition.def_version.desc())).all()
    if not rows:
        raise ServiceError(
            f"No approved workflow for {entity.replace('_', ' ')}" + (f" with key '{key}'" if key else ""),
            code="no_workflow",
        )
    if len({r.key for r in rows}) > 1:
        raise ServiceError(
            "Several approved workflows apply; choose one",
            code="ambiguous_workflow",
            details={"keys": [r.key for r in rows]},
        )
    return rows[0]


def parsed(d: WorkflowDefinition) -> WorkflowDef:
    return WorkflowDef.model_validate(d.definition)


# --------------------------------------------------------- notifications
def role_users(ctx, role: str, school_id: uuid.UUID | None, same_school: bool) -> list[uuid.UUID]:
    rows = ctx.db.scalars(
        select(Membership).where(
            Membership.workspace_id == ctx.workspace_id, Membership.role == role, Membership.active.is_(True)
        )
    ).all()
    out = []
    for m in rows:
        if same_school and school_id is not None and m.school_ids is not None and str(school_id) not in m.school_ids:
            continue
        out.append(m.user_id)
    return out


def notify(ctx, user_ids, kind: str, title_en: str, title_gu: str | None, link: str | None, inst) -> None:
    esvc = engine_records(ctx)
    for uid in dict.fromkeys(u for u in user_ids if u is not None):
        esvc.create(
            "notification",
            {
                "user_id": str(uid),
                "kind": kind,
                "title_en": title_en[:300],
                "title_gu": (title_gu or "")[:300] or None,
                "link": link,
                "entity": inst.entity,
                "record_id": str(inst.record_id),
            },
        )
        dispatch(Message(uid, kind, title_en, title_gu, link))


# ------------------------------------------------------------- lifecycle
def _history(inst: WorkflowInstance, ctx, step: str | None, action: str, comment: str | None) -> list:
    return [
        *(inst.history or []),
        {"at": utcnow().isoformat(), "by": str(ctx.user.id), "step": step, "action": action, "comment": comment},
    ]


def _open_task(ctx, inst: WorkflowInstance, defn: WorkflowDef, idx: int, assignee: uuid.UUID | None = None):
    esvc = engine_records(ctx)
    step = defn.steps[idx]
    due = today() + dt.timedelta(days=step.sla_days) if step.sla_days is not None else None
    task = esvc.create(
        "workflow_task",
        {
            "instance_id": str(inst.id),
            "step_index": idx,
            "step_key": step.key,
            "name_en": step.name_en,
            "name_gu": step.name_gu,
            "assigned_role": step.role,
            "assignee_user_id": str(assignee) if assignee else None,
            "school_id": str(inst.school_id) if inst.school_id else None,
            "status": "open",
            "due_date": due.isoformat() if due else None,
        },
    )
    esvc.update("workflow_instance", inst.id, {"current_step": idx, "status": "in_progress"})
    users = [assignee] if assignee else role_users(ctx, step.role, inst.school_id, step.same_school)
    notify(
        ctx,
        users,
        "task_assigned",
        f"Action needed: {inst.title_en} ({step.name_en})",
        f"કાર્યવાહી જરૂરી: {inst.title_gu or inst.title_en} ({step.name_gu or step.name_en})",
        f"/workflow/?task={task.id}",
        inst,
    )
    return task


def _begin(ctx, inst: WorkflowInstance, defn: WorkflowDef, target: WorkflowTarget, record) -> None:
    idx = next_step(defn, _facts_for_eval(inst), -1)
    if idx is None:
        raise ServiceError("No step of this workflow applies to this record", code="no_applicable_step")
    if target.on_start:
        target.on_start(ctx, record)
    _open_task(ctx, inst, defn, idx)


def start(ctx, entity: str, record_id: uuid.UUID, key: str | None = None) -> WorkflowInstance:
    ctx.require("workflow.act")
    target = target_for(entity)
    record = ctx.records.get(entity, record_id)
    ctx.require(ENTITY_PERMISSIONS[entity][1])  # submitting is a change to the record
    active = ctx.db.scalars(
        ctx.records.query("workflow_instance").where(
            WorkflowInstance.entity == entity,
            WorkflowInstance.record_id == record.id,
            WorkflowInstance.status.in_(OPEN_STATES),
        )
    ).first()
    if active is not None:
        raise VersionConflict("This record is already in a workflow", code="already_in_workflow")
    d = load_definition(ctx, entity, key)
    defn = parsed(d)
    title_en, title_gu = target.describe(ctx, record)
    esvc = engine_records(ctx)
    inst = esvc.create(
        "workflow_instance",
        {
            "definition_id": str(d.id),
            "definition_key": d.key,
            "entity": entity,
            "record_id": str(record.id),
            "school_id": str(sid) if (sid := school_of(ctx, record)) else None,
            "title_en": title_en,
            "title_gu": title_gu,
            "status": "in_progress",
            "submitted_by": str(ctx.user.id),
            "submitted_at": utcnow().isoformat(),
            "facts": _jsonable(target.facts(ctx, record)),
            "history": [{"at": utcnow().isoformat(), "by": str(ctx.user.id), "step": None, "action": "submit"}],
        },
    )
    _begin(ctx, inst, defn, target, record)
    esvc.audit(
        "workflow.start", entity, record.id, {"instance_id": str(inst.id), "definition": f"{d.key} v{d.def_version}"}
    )
    return inst


def _jsonable(facts: dict) -> dict:
    def conv(v):
        if isinstance(v, dict):
            return {k: conv(x) for k, x in v.items()}
        if isinstance(v, list):
            return [conv(x) for x in v]
        return to_json(v)

    return conv(facts)


def _facts_for_eval(inst: WorkflowInstance) -> dict:
    """Facts are stored as JSON; record columns are read back with their column type
    (Decimal, date), so ``days > 10`` compares numbers, never text."""
    spec = ENTITIES[inst.entity]
    cols = set(spec.fields)
    out = {}
    for k, v in (inst.facts or {}).items():
        if k in cols and v is not None:
            v = from_json(spec, k, v)
            if isinstance(v, uuid.UUID):
                v = str(v)
        out[k] = v
    return out


def check_can_act(ctx, task: WorkflowTask, inst: WorkflowInstance, step: StepDef, action: str) -> bool:
    """Raise Forbidden unless the user may take ``action`` on ``task``.
    Returns True when an owner is deciding their own submission (audited)."""
    if not ctx.actor.can("workflow.act"):
        raise Forbidden("Permission required: workflow.act")
    if action not in step.actions:
        raise Forbidden(f"'{action}' is not allowed at step '{step.name_en}'", code="action_not_allowed")
    owner = ctx.membership.role == "owner"
    if not owner:
        if task.assignee_user_id is not None and task.assignee_user_id != ctx.user.id:
            raise Forbidden("This task is assigned to another user", code="not_assignee")
        if task.assignee_user_id is None and ctx.membership.role != task.assigned_role:
            raise Forbidden(f"This task is for the role '{task.assigned_role}'", code="wrong_role")
        if (
            step.same_school
            and task.school_id is not None
            and ctx.actor.school_ids is not None
            and str(task.school_id) not in {str(s) for s in ctx.actor.school_ids}
        ):
            raise Forbidden("This task belongs to another school", code="wrong_school")
    self_decided = action in DECISIONS and inst.submitted_by == ctx.user.id
    if self_decided and not owner:
        raise Forbidden("The person who submitted a record cannot approve or reject it", code="maker_checker")
    return self_decided


def act(ctx, task_id: uuid.UUID, action: str, comment: str | None) -> WorkflowInstance:
    """Take ``action`` on a task. Atomic: if anything fails (e.g. a completion hook finds
    too little leave balance at the final approval) nothing is written, the task stays
    open and the error goes back to the acting user."""
    savepoint = ctx.db.begin_nested()
    try:
        inst = _act(ctx, task_id, action, comment)
    except ServiceError as exc:
        savepoint.rollback()
        exc.details = {**exc.details, "task_id": str(task_id), "task_kept_open": True}
        raise
    except BaseException:
        savepoint.rollback()
        raise
    savepoint.commit()
    return inst


def _act(ctx, task_id: uuid.UUID, action: str, comment: str | None) -> WorkflowInstance:
    esvc = engine_records(ctx)
    task = esvc.get("workflow_task", task_id)
    if task.status != "open":
        raise VersionConflict(f"This task is already {task.status}", code="task_closed")
    inst = esvc.get("workflow_instance", task.instance_id)
    if inst.status != "in_progress":
        raise VersionConflict(f"This workflow is {inst.status}", code="workflow_closed")
    d = esvc.get("workflow_definition", inst.definition_id, include_deleted=True)
    defn = parsed(d)
    step = defn.steps[task.step_index]
    self_decided = check_can_act(ctx, task, inst, step, action)
    if action in ("reject", "return") and not (comment and comment.strip()):
        raise ServiceError("A comment is required to reject or send back", code="comment_required")
    target = target_for(inst.entity)
    history = _history(inst, ctx, step.key, action, comment)
    audit = {"instance_id": str(inst.id), "task_id": str(task.id), "step": step.key, "comment": comment}
    if self_decided:
        audit["self_decided"] = True

    if action == "comment":
        esvc.update("workflow_instance", inst.id, {"history": history})
        esvc.audit("workflow.comment", inst.entity, inst.record_id, audit)
        return inst

    now = utcnow().isoformat()
    esvc.update(
        "workflow_task",
        task.id,
        {
            "status": "returned" if action == "return" else "done",
            "action": action,
            "acted_by": str(ctx.user.id),
            "acted_at": now,
            "comment": comment,
        },
    )
    esvc.update("workflow_instance", inst.id, {"history": history})
    esvc.audit(f"workflow.{action}", inst.entity, inst.record_id, audit)

    if action == "approve":
        idx = next_step(defn, _facts_for_eval(inst), task.step_index)
        if idx is not None:
            _open_task(ctx, inst, defn, idx)
            return inst
        return _decide(ctx, inst, target, "approved", comment)
    if action == "reject":
        return _decide(ctx, inst, target, "rejected", comment)
    # return: reopen the previous step that was approved, else back to the submitter
    prev = ctx.db.scalars(
        esvc.query("workflow_task")
        .where(
            WorkflowTask.instance_id == inst.id,
            WorkflowTask.status == "done",
            WorkflowTask.step_index < task.step_index,
        )
        .order_by(WorkflowTask.step_index.desc(), WorkflowTask.acted_at.desc())
    ).first()
    if prev is not None:
        _open_task(ctx, inst, defn, prev.step_index, assignee=prev.acted_by)
        return inst
    esvc.update("workflow_instance", inst.id, {"status": "returned", "current_step": None})
    record = ctx.records.get(inst.entity, inst.record_id)
    if target.on_returned:
        target.on_returned(ctx, record)
    notify(
        ctx,
        [inst.submitted_by],
        "returned",
        f"Sent back: {inst.title_en}",
        f"પરત મોકલેલ: {inst.title_gu or inst.title_en}",
        target.link(record),
        inst,
    )
    return inst


def _decide(
    ctx, inst: WorkflowInstance, target: WorkflowTarget, outcome: str, comment: str | None = None
) -> WorkflowInstance:
    esvc = engine_records(ctx)
    record = ctx.records.get(inst.entity, inst.record_id)
    # the hook runs first: if it fails, the instance is not marked decided
    if target.on_decided:
        target.on_decided(ctx, record, outcome, Decision(inst, comment))
    esvc.update(
        "workflow_instance",
        inst.id,
        {"status": outcome, "current_step": None, "decided_by": str(ctx.user.id), "decided_at": utcnow().isoformat()},
    )
    esvc.audit(
        f"workflow.{outcome}",
        inst.entity,
        inst.record_id,
        {"instance_id": str(inst.id), "hook": target.on_decided is not None},
    )
    word_en, word_gu = ("Approved", "મંજૂર") if outcome == "approved" else ("Rejected", "નામંજૂર")
    notify(
        ctx,
        [inst.submitted_by],
        "decided",
        f"{word_en}: {inst.title_en}",
        f"{word_gu}: {inst.title_gu or inst.title_en}",
        target.link(record),
        inst,
    )
    return inst


def resubmit(ctx, instance_id: uuid.UUID, comment: str | None) -> WorkflowInstance:
    ctx.require("workflow.act")
    esvc = engine_records(ctx)
    inst = esvc.get("workflow_instance", instance_id)
    if inst.status != "returned":
        raise VersionConflict("Only a returned record can be resubmitted", code="not_returned")
    if inst.submitted_by != ctx.user.id and ctx.membership.role != "owner":
        raise Forbidden("Only the submitter can resubmit", code="not_submitter")
    target = target_for(inst.entity)
    record = ctx.records.get(inst.entity, inst.record_id)
    ctx.require(ENTITY_PERMISSIONS[inst.entity][1])
    d = esvc.get("workflow_definition", inst.definition_id, include_deleted=True)
    facts = _jsonable(target.facts(ctx, record))
    esvc.update(
        "workflow_instance",
        inst.id,
        {
            "facts": facts,
            "history": _history(inst, ctx, None, "resubmit", comment),
            "submitted_at": utcnow().isoformat(),
        },
    )
    _begin(ctx, inst, parsed(d), target, record)
    esvc.audit("workflow.resubmit", inst.entity, inst.record_id, {"instance_id": str(inst.id)})
    return inst


def cancel(ctx, instance_id: uuid.UUID, comment: str | None) -> WorkflowInstance:
    esvc = engine_records(ctx)
    inst = esvc.get("workflow_instance", instance_id)
    if inst.status not in OPEN_STATES:
        raise VersionConflict(f"This workflow is {inst.status}", code="workflow_closed")
    if inst.submitted_by != ctx.user.id and not ctx.actor.can("workflow.manage"):
        raise Forbidden("Only the submitter or a workflow manager can withdraw this", code="not_submitter")
    for t in ctx.db.scalars(
        esvc.query("workflow_task").where(WorkflowTask.instance_id == inst.id, WorkflowTask.status == "open")
    ):
        esvc.update("workflow_task", t.id, {"status": "cancelled"})
    esvc.update(
        "workflow_instance",
        inst.id,
        {"status": "cancelled", "current_step": None, "history": _history(inst, ctx, None, "cancel", comment)},
    )
    esvc.audit("workflow.cancel", inst.entity, inst.record_id, {"instance_id": str(inst.id), "comment": comment})
    return inst
