from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.models import ChangeLog, SyncConflict
from app.sync.registry import ENTITIES
from app.sync.service import PushChange

from .deps import WorkspaceContext, workspace_context

router = APIRouter(prefix="/sync", tags=["sync"])


class ChangeIn(BaseModel):
    change_id: uuid.UUID
    entity: str
    record_id: uuid.UUID
    op: str = Field(pattern="^(upsert|delete)$")
    base_version: int = Field(ge=0)
    fields: dict = Field(default_factory=dict)
    changed_fields: list[str] | None = None


class PushIn(BaseModel):
    changes: list[ChangeIn]
    # browser caches ask for records echoed back with sensitive fields masked
    masked: bool = False


@router.post("/push")
def push(body: PushIn, ctx: WorkspaceContext = Depends(workspace_context)):
    if len(body.changes) > ctx.settings.sync_push_max_changes:
        raise HTTPException(413, f"At most {ctx.settings.sync_push_max_changes} changes per push")
    results = ctx.records.push([PushChange(**c.model_dump()) for c in body.changes], masked=body.masked)
    ctx.commit()  # results are only returned once durably stored
    return {"results": results}


@router.get("/pull")
def pull(
    since: int = Query(0, ge=0),
    limit: int | None = Query(None, ge=1, le=2000),
    entities: str | None = Query(None, max_length=2000, description="Comma-separated entity names to include"),
    masked: bool = Query(False, description="Mask sensitive fields even for users allowed to read them"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    wanted = None
    if entities:
        wanted = {e.strip() for e in entities.split(",") if e.strip()}
        unknown = wanted - set(ENTITIES)
        if unknown:
            raise HTTPException(422, f"Unknown entities: {', '.join(sorted(unknown))}")
    data = ctx.records.pull(since, limit or ctx.settings.sync_pull_page_size, entities=wanted, masked=masked)
    ctx.commit()
    return data


@router.get("/status")
def status(ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("sync.use")
    latest = ctx.db.scalar(select(func.max(ChangeLog.seq))) or 0
    # count only the conflicts this user may see (entity read permission and row visibility),
    # the same rule as the conflict list
    svc = ctx.records
    open_conflicts = sum(
        svc.can_see_conflict(c) for c in ctx.db.scalars(select(SyncConflict).where(SyncConflict.status == "open"))
    )
    return {"latest_cursor": latest, "open_conflicts": open_conflicts, "entities": sorted(ENTITIES)}


@router.get("/conflicts")
def conflicts(
    status: str = Query("open", pattern="^(open|resolved|all)$"), ctx: WorkspaceContext = Depends(workspace_context)
):
    ctx.require("sync.use")
    stmt = select(SyncConflict).order_by(SyncConflict.created_at.desc()).limit(200)
    if status != "all":
        stmt = stmt.where(SyncConflict.status == status)
    svc = ctx.records
    # a conflict carries record data: show it only to readers of that entity and row
    return [svc.conflict_view(c) for c in ctx.db.scalars(stmt) if svc.can_see_conflict(c)]


@router.get("/conflicts/{conflict_id}")
def conflict(conflict_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("sync.use")
    c = ctx.db.get(SyncConflict, conflict_id)
    svc = ctx.records
    if c is None or not svc.can_see_conflict(c):
        raise HTTPException(404, "Conflict not found")
    view = svc.conflict_view(c)
    if c.status == "resolved":
        spec = ENTITIES[c.entity]
        obj = ctx.db.get(spec.model, c.record_id)
        if obj is not None:
            view["record"] = svc._sync_view(spec, obj)
    return view


class ResolveIn(BaseModel):
    strategy: str = Field(pattern="^(server|client|merge)$")
    fields: dict | None = None


@router.post("/conflicts/{conflict_id}/resolve")
def resolve(conflict_id: uuid.UUID, body: ResolveIn, ctx: WorkspaceContext = Depends(workspace_context)):
    out = ctx.records.resolve_conflict(conflict_id, body.strategy, body.fields)
    ctx.commit()
    return out
