"""Workflow engine API: definitions (approved before use), instances, task inbox, notifications."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, or_, select

from app.core.db import utcnow
from app.core.permissions import BUILTIN_ROLES
from app.models import CustomRole, Notification, WorkflowDefinition, WorkflowInstance, WorkflowTask
from app.sync.registry import ENTITIES
from app.sync.service import Forbidden, ServiceError
from app.workflow import engine, gate
from app.workflow import hooks as _hooks  # noqa: F401  (registers leave/service-book/pension hooks)
from app.workflow.definition import ACTIONS, WorkflowDef, check_conditions
from app.workflow.targets import TARGETS

from .deps import WorkspaceContext, workspace_context

router = APIRouter(prefix="/workflow", tags=["workflow"])
SAMPLE = Path(__file__).resolve().parent.parent / "workflow" / "packs" / "sample_workflows.json"
NOTICE_EN = (
    "Workflow routing follows the approved definition configured in this workspace. "
    "An approval here records the office's decision; it is not a government sanction by itself."
)
NOTICE_GU = "વર્કફ્લો આ કાર્યક્ષેત્રમાં મંજૂર થયેલ વ્યાખ્યા મુજબ ચાલે છે. અહીંની મંજૂરી કચેરીનો નિર્ણય નોંધે છે; તે પોતે સરકારી મંજૂરી નથી."


# ------------------------------------------------------------- helpers
def _roles(ctx: WorkspaceContext) -> dict[str, dict]:
    out = {k: {"key": k, "name_en": v["name_en"], "name_gu": v["name_gu"]} for k, v in BUILTIN_ROLES.items()}
    for r in ctx.db.scalars(select(CustomRole).where(CustomRole.tenant_id == ctx.tenant_id)):
        out[r.key] = {"key": r.key, "name_en": r.name_en, "name_gu": r.name_gu}
    return out


def _validate(ctx: WorkspaceContext, entity: str, definition: dict) -> WorkflowDef:
    target = TARGETS.get(entity)
    if target is None:
        raise ServiceError(f"Records of type '{entity}' cannot go through a workflow", code="unknown_workflow_entity")
    try:
        defn = WorkflowDef.model_validate(definition)
    except ValidationError as exc:
        raise HTTPException(422, detail={"code": "invalid_workflow", "errors": exc.errors(include_url=False)})
    roles = _roles(ctx)
    unknown = sorted({s.role for s in defn.steps} - set(roles))
    if unknown:
        raise ServiceError(f"Unknown role(s): {', '.join(unknown)}", code="unknown_role")
    errors = check_conditions(defn, target.known_fields(ENTITIES[entity].model))
    if errors:
        raise ServiceError("A step condition is not valid", code="invalid_condition", details={"errors": errors})
    return defn


def _task_view(ctx: WorkspaceContext, t: WorkflowTask, inst: WorkflowInstance | None = None) -> dict:
    d = ctx.records.to_dict("workflow_task", t) | {"overdue": engine.is_overdue(t)}
    if inst is not None:
        target = TARGETS.get(inst.entity)
        d["instance"] = {
            "id": str(inst.id),
            "entity": inst.entity,
            "record_id": str(inst.record_id),
            "title_en": inst.title_en,
            "title_gu": inst.title_gu,
            "status": inst.status,
            "submitted_by": str(inst.submitted_by) if inst.submitted_by else None,
            "submitted_at": inst.submitted_at.isoformat() if inst.submitted_at else None,
            "facts": inst.facts,
        }
        d["record_link"] = _link(ctx, inst, target)
        d["can_act"] = t.status == "open" and _can_act(ctx, t, inst)
    return d


def _link(ctx, inst: WorkflowInstance, target) -> str | None:
    if target is None:
        return None
    model = ENTITIES[inst.entity].model
    obj = ctx.db.get(model, inst.record_id)
    return target.link(obj) if obj is not None else None


def _can_act(ctx, t: WorkflowTask, inst: WorkflowInstance) -> bool:
    try:
        d = ctx.db.get(WorkflowDefinition, inst.definition_id)
        step = engine.parsed(d).steps[t.step_index]
        engine.check_can_act(ctx, t, inst, step, "approve")
        return True
    except (Forbidden, ValidationError, IndexError, AttributeError):
        return False


def _instance_view(ctx: WorkspaceContext, inst: WorkflowInstance) -> dict:
    svc = ctx.records
    tasks = ctx.db.scalars(
        svc.query("workflow_task").where(WorkflowTask.instance_id == inst.id).order_by(WorkflowTask.created_at)
    ).all()
    return svc.to_dict("workflow_instance", inst) | {
        "tasks": [_task_view(ctx, t) for t in tasks],
        "record_link": _link(ctx, inst, TARGETS.get(inst.entity)),
        "notice_en": NOTICE_EN,
        "notice_gu": NOTICE_GU,
    }


# --------------------------------------------------------- definitions
class DefinitionIn(BaseModel):
    key: str = Field(pattern="^[a-z][a-z0-9_]{0,62}$")
    entity: str = Field(max_length=40)
    name_en: str = Field(min_length=1, max_length=300)
    name_gu: str | None = Field(None, max_length=300)
    definition: dict


class DefinitionPatch(BaseModel):
    name_en: str | None = Field(None, min_length=1, max_length=300)
    name_gu: str | None = Field(None, max_length=300)
    definition: dict | None = None
    expected_version: int | None = None


class NoteIn(BaseModel):
    note: str = Field(min_length=5, max_length=2000)


@router.get("/meta")
def meta(ctx: WorkspaceContext = Depends(workspace_context)):
    """Entity types that can go through a workflow, roles and actions (for the editor)."""
    ctx.require("workflow.read")
    return {
        "entities": [
            {"key": t.entity, "label_en": t.label_en, "label_gu": t.label_gu, "has_hook": t.on_decided is not None}
            for t in TARGETS.values()
        ],
        "roles": list(_roles(ctx).values()),
        "actions": list(ACTIONS),
    }


@router.get("/definitions")
def list_definitions(entity: str | None = None, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    stmt = svc.query("workflow_definition").order_by(WorkflowDefinition.key, WorkflowDefinition.def_version.desc())
    if entity:
        stmt = stmt.where(WorkflowDefinition.entity == entity)
    return [svc.to_dict("workflow_definition", d) for d in ctx.db.scalars(stmt)]


@router.get("/definitions/{definition_id}")
def get_definition(definition_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    return ctx.records.to_dict("workflow_definition", ctx.records.get("workflow_definition", definition_id))


@router.post("/definitions", status_code=201)
def create_definition(body: DefinitionIn, ctx: WorkspaceContext = Depends(workspace_context)):
    defn = _validate(ctx, body.entity, body.definition)
    svc = ctx.records
    exists = ctx.db.scalars(svc.query("workflow_definition").where(WorkflowDefinition.key == body.key)).first()
    if exists is not None:
        raise ServiceError(f"A workflow with key '{body.key}' exists; create a new version of it", code="duplicate_key")
    d = svc.create(
        "workflow_definition",
        {
            **body.model_dump(mode="json"),
            "definition": defn.model_dump(mode="json"),
            "status": "draft",
            "def_version": 1,
        },
    )
    ctx.commit()
    return svc.to_dict("workflow_definition", d)


@router.post("/definitions/import-sample", status_code=201)
def import_sample(ctx: WorkspaceContext = Depends(workspace_context)):
    """Sample definitions as DRAFTS (roles, conditions and SLA days marked VERIFY)."""
    svc = ctx.records
    out = []
    for item in json.loads(SAMPLE.read_text(encoding="utf-8"))["workflows"]:
        exists = ctx.db.scalars(svc.query("workflow_definition").where(WorkflowDefinition.key == item["key"])).first()
        if exists is not None:
            continue
        defn = _validate(ctx, item["entity"], item["definition"])
        d = svc.create(
            "workflow_definition",
            {**item, "definition": defn.model_dump(mode="json"), "status": "draft", "def_version": 1},
        )
        svc.audit("workflow_definition.import_sample", "workflow_definition", d.id, {"key": item["key"]})
        out.append(svc.to_dict("workflow_definition", d))
    ctx.commit()
    return out


@router.patch("/definitions/{definition_id}")
def update_definition(
    definition_id: uuid.UUID, body: DefinitionPatch, ctx: WorkspaceContext = Depends(workspace_context)
):
    svc = ctx.records
    fields = body.model_dump(mode="json", exclude_unset=True)
    expected = fields.pop("expected_version", None)
    if "definition" in fields:
        d = svc.get("workflow_definition", definition_id)
        fields["definition"] = _validate(ctx, d.entity, fields["definition"]).model_dump(mode="json")
    d = svc.update("workflow_definition", definition_id, fields, expected_version=expected)
    ctx.commit()
    return svc.to_dict("workflow_definition", d)


@router.post("/definitions/{definition_id}/approve")
def approve_definition(definition_id: uuid.UUID, body: NoteIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("workflow.manage")
    svc = ctx.records
    d = svc.get("workflow_definition", definition_id)
    if d.status != "draft":
        raise Forbidden(f"Only a draft can be approved (this workflow is {d.status})")
    _validate(ctx, d.entity, d.definition)
    self_approved = d.updated_by == ctx.user.id
    if self_approved and ctx.membership.role != "owner":
        raise Forbidden("A workflow must be approved by someone other than its last editor", code="maker_checker")
    older = ctx.db.scalars(
        svc.query("workflow_definition").where(
            WorkflowDefinition.key == d.key, WorkflowDefinition.status == "approved", WorkflowDefinition.id != d.id
        )
    ).all()
    for o in older:  # running instances keep the version they started with
        svc.update("workflow_definition", o.id, {"status": "retired"}, unlock=True)
    d = svc.update(
        "workflow_definition",
        definition_id,
        {
            "status": "approved",
            "approved_by": str(ctx.user.id),
            "approved_at": utcnow().isoformat(),
            "approval_note": body.note,
        },
    )
    svc.audit(
        "workflow_definition.approve", "workflow_definition", d.id, {"self_approved": self_approved, "note": body.note}
    )
    ctx.commit()
    return svc.to_dict("workflow_definition", d)


@router.post("/definitions/{definition_id}/new-version", status_code=201)
def new_version(definition_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    d = svc.get("workflow_definition", definition_id)
    latest = ctx.db.scalars(
        svc.query("workflow_definition")
        .where(WorkflowDefinition.key == d.key)
        .order_by(WorkflowDefinition.def_version.desc())
    ).first()
    if latest.status == "draft":
        raise ServiceError("A draft version already exists; edit that one", code="draft_exists")
    n = svc.create(
        "workflow_definition",
        {
            "key": d.key,
            "def_version": latest.def_version + 1,
            "entity": d.entity,
            "name_en": d.name_en,
            "name_gu": d.name_gu,
            "definition": d.definition,
            "status": "draft",
        },
    )
    ctx.commit()
    return svc.to_dict("workflow_definition", n)


# ----------------------------------------------------------- instances
class StartIn(BaseModel):
    entity: str = Field(max_length=40)
    record_id: uuid.UUID
    definition_key: str | None = Field(None, max_length=63)


class CommentIn(BaseModel):
    comment: str | None = Field(None, max_length=2000)


@router.post("/instances", status_code=201)
def start_instance(body: StartIn, ctx: WorkspaceContext = Depends(workspace_context)):
    inst = engine.start(ctx, body.entity, body.record_id, body.definition_key)
    ctx.commit()
    return _instance_view(ctx, inst)


@router.get("/instances")
def list_instances(
    entity: str | None = None,
    record_id: uuid.UUID | None = None,
    status: str | None = Query(None, pattern="^(in_progress|returned|approved|rejected|cancelled)$"),
    mine: bool = False,
    ctx: WorkspaceContext = Depends(workspace_context),
):
    svc = ctx.records
    stmt = svc.query("workflow_instance").order_by(WorkflowInstance.created_at.desc())
    if entity:
        stmt = stmt.where(WorkflowInstance.entity == entity)
    if record_id:
        stmt = stmt.where(WorkflowInstance.record_id == record_id)
    if status:
        stmt = stmt.where(WorkflowInstance.status == status)
    if mine:
        stmt = stmt.where(WorkflowInstance.submitted_by == ctx.user.id)
    return [svc.to_dict("workflow_instance", i) for i in ctx.db.scalars(stmt.limit(500))]


@router.get("/instances/{instance_id}")
def get_instance(instance_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    return _instance_view(ctx, ctx.records.get("workflow_instance", instance_id))


@router.post("/instances/{instance_id}/resubmit")
def resubmit(instance_id: uuid.UUID, body: CommentIn, ctx: WorkspaceContext = Depends(workspace_context)):
    inst = engine.resubmit(ctx, instance_id, body.comment)
    ctx.commit()
    return _instance_view(ctx, inst)


@router.post("/instances/{instance_id}/cancel")
def cancel(instance_id: uuid.UUID, body: CommentIn, ctx: WorkspaceContext = Depends(workspace_context)):
    inst = engine.cancel(ctx, instance_id, body.comment)
    ctx.commit()
    return _instance_view(ctx, inst)


@router.get("/records/{entity}")
def record_status(
    entity: str,
    record_id: list[uuid.UUID] | None = Query(None),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    """For record pages: whether a workflow is required for this entity type, and the
    latest instance (status, current step, open task) of each record."""
    if entity not in TARGETS:
        raise ServiceError(f"Records of type '{entity}' cannot go through a workflow", code="unknown_workflow_entity")
    return gate.record_status(ctx, entity, record_id)


# ---------------------------------------------------------------- inbox
@router.get("/inbox")
def inbox(
    status: str = Query("open", pattern="^(open|done|returned|cancelled|all)$"),
    entity: str | None = None,
    overdue: bool = False,
    all_roles: bool = False,
    ctx: WorkspaceContext = Depends(workspace_context),
):
    """Tasks for my role (or assigned to me). Owners and workflow managers may see every
    role's tasks with ``all_roles=true``."""
    svc = ctx.records
    stmt = select(WorkflowTask, WorkflowInstance).join(
        WorkflowInstance, WorkflowInstance.id == WorkflowTask.instance_id
    )
    stmt = stmt.where(WorkflowTask.deleted_at.is_(None))
    svc.query("workflow_task")  # permission check (workflow.read)
    if not (all_roles and (ctx.membership.role == "owner" or ctx.actor.can("workflow.manage"))):
        stmt = stmt.where(
            or_(
                WorkflowTask.assignee_user_id == ctx.user.id,
                (WorkflowTask.assignee_user_id.is_(None)) & (WorkflowTask.assigned_role == ctx.membership.role),
            )
        )
    if status != "all":
        stmt = stmt.where(WorkflowTask.status == status)
    if entity:
        stmt = stmt.where(WorkflowInstance.entity == entity)
    if overdue:
        stmt = stmt.where(WorkflowTask.status == "open", WorkflowTask.due_date < engine.today())
    schools = {str(s) for s in ctx.actor.school_ids} if ctx.actor.school_ids is not None else None
    out = []
    for t, inst in ctx.db.execute(
        stmt.order_by(WorkflowTask.due_date.is_(None), WorkflowTask.due_date, WorkflowTask.created_at).limit(500)
    ):
        if schools is not None and t.school_id is not None and str(t.school_id) not in schools:
            continue
        out.append(_task_view(ctx, t, inst))
    return {"tasks": out, "today": engine.today().isoformat(), "notice_en": NOTICE_EN, "notice_gu": NOTICE_GU}


@router.get("/tasks/{task_id}")
def get_task(task_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    t = ctx.records.get("workflow_task", task_id)
    inst = ctx.records.get("workflow_instance", t.instance_id)
    return _task_view(ctx, t, inst)


class ActIn(BaseModel):
    action: str = Field(pattern="^(approve|reject|return|comment)$")
    comment: str | None = Field(None, max_length=2000)


@router.post("/tasks/{task_id}/act")
def act(task_id: uuid.UUID, body: ActIn, ctx: WorkspaceContext = Depends(workspace_context)):
    inst = engine.act(ctx, task_id, body.action, body.comment)
    ctx.commit()
    return _instance_view(ctx, inst)


# -------------------------------------------------------- notifications
def _my_notifications(ctx: WorkspaceContext):
    return ctx.records.query("notification").where(Notification.user_id == ctx.user.id)


@router.get("/notifications")
def notifications(
    unread: bool = False, limit: int = Query(50, ge=1, le=200), ctx: WorkspaceContext = Depends(workspace_context)
):
    stmt = _my_notifications(ctx)
    if unread:
        stmt = stmt.where(Notification.read_at.is_(None))
    rows = ctx.db.scalars(stmt.order_by(Notification.created_at.desc()).limit(limit))
    return [ctx.records.to_dict("notification", n) for n in rows]


@router.get("/notifications/unread-count")
def unread_count(ctx: WorkspaceContext = Depends(workspace_context)):
    stmt = _my_notifications(ctx).where(Notification.read_at.is_(None))
    return {"unread": ctx.db.scalar(select(func.count()).select_from(stmt.subquery())) or 0}


@router.post("/notifications/{notification_id}/read")
def mark_read(notification_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    esvc = engine.engine_records(ctx)
    n = esvc.get("notification", notification_id)
    if n.user_id != ctx.user.id:
        raise HTTPException(404, "notification not found")
    if n.read_at is None:
        esvc.update("notification", n.id, {"read_at": utcnow().isoformat()})
        ctx.commit()
    return esvc.to_dict("notification", n)


@router.post("/notifications/read-all")
def mark_all_read(ctx: WorkspaceContext = Depends(workspace_context)):
    esvc = engine.engine_records(ctx)
    now = utcnow().isoformat()
    rows = ctx.db.scalars(_my_notifications(ctx).where(Notification.read_at.is_(None))).all()
    for n in rows:
        esvc.update("notification", n.id, {"read_at": now})
    ctx.commit()
    return {"marked": len(rows)}
