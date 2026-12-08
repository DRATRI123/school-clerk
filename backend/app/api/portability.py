"""Per-workspace export and restore (owner only, audited), and creating the empty
workspace a restore goes into."""

from __future__ import annotations

import datetime as dt
import re
import tempfile

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.dataport.workspace import export_summary, export_workspace, restore_workspace, workspace_is_empty
from app.files.validation import content_disposition
from app.models import Membership, Plan, Subscription, Workspace

from .deps import WorkspaceContext, workspace_context

router = APIRouter(prefix="/portability", tags=["data portability"])

# Largest export a restore accepts (uncompressed total).
RESTORE_MAX_BYTES = 8 * 1024 * 1024 * 1024


def _owner(ctx: WorkspaceContext) -> None:
    ctx.require("data.export")
    if ctx.membership.role != "owner":
        raise HTTPException(403, "Only the workspace owner may export or restore the whole workspace")


@router.get("/status")
def status(ctx: WorkspaceContext = Depends(workspace_context)):
    _owner(ctx)
    return {"empty": workspace_is_empty(ctx.db), "deployment_mode": ctx.settings.deployment_mode}


@router.get("/export")
def export(ctx: WorkspaceContext = Depends(workspace_context)):
    """The whole workspace as one ZIP (records as JSON lines, files, manifest with checksums)."""
    _owner(ctx)
    ws = ctx.db.get(Workspace, ctx.workspace_id)
    out = tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024)
    svc = ctx.records
    manifest = export_workspace(svc, ctx.settings, workspace_name=ws.name if ws else "", out=out)
    svc.audit("data.export", "workspace", ctx.workspace_id, export_summary(manifest))
    ctx.commit()
    out.seek(0)
    slug = re.sub(r"[^A-Za-z0-9]+", "-", ws.name if ws else "workspace").strip("-")[:40] or "workspace"
    name = f"scp-export-{slug}-{dt.date.today().isoformat()}.zip"

    def chunks():
        try:
            while block := out.read(1024 * 1024):
                yield block
        finally:
            out.close()

    return StreamingResponse(
        chunks(),
        media_type="application/zip",
        headers={"Content-Disposition": content_disposition("attachment", name), "Cache-Control": "no-store"},
    )


@router.post("/restore")
def restore(file: UploadFile = File(...), ctx: WorkspaceContext = Depends(workspace_context)):
    """Restore an export into this workspace, which must be new and empty."""
    _owner(ctx)
    if ctx.settings.deployment_mode != "cloud":
        raise HTTPException(409, "Restore runs on the server; desktop computers receive the data by sync")
    result = restore_workspace(ctx.records, ctx.settings, file.file, max_bytes=RESTORE_MAX_BYTES)
    ctx.commit()
    return result


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)


@router.post("/workspaces", status_code=201)
def create_workspace(body: WorkspaceIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """A new, empty workspace in this account (the current user becomes its owner), e.g.
    to restore an export into."""
    if ctx.membership.role != "owner":
        raise HTTPException(403, "Only an owner may create workspaces")
    sub = ctx.db.scalars(select(Subscription).order_by(Subscription.created_at.desc())).first()
    plan = ctx.db.scalars(select(Plan).where(Plan.key == sub.plan_key)).first() if sub else None
    limit = (plan.limits or {}).get("workspaces", -1) if plan else -1
    count = ctx.db.scalar(select(func.count()).select_from(Workspace))
    if limit is not None and limit >= 0 and count >= limit:
        raise HTTPException(402, f"Your plan allows {limit} workspaces. Upgrade to add more.")
    ws = Workspace(tenant_id=ctx.tenant_id, name=" ".join(body.name.split()))
    ctx.db.add(ws)
    ctx.db.flush()
    ctx.db.add(Membership(tenant_id=ctx.tenant_id, workspace_id=ws.id, user_id=ctx.user.id, role="owner"))
    ctx.records.audit("workspace.create", "workspace", ws.id, {"name": ws.name})
    ctx.commit()
    return {"workspace_id": str(ws.id), "name": ws.name}
