"""Report builder (Part 16): metadata for the visual builder, ad-hoc and saved
reports, XLSX/PDF export, and a simple universal search."""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import or_

from app.models import Employee, FormDefinition, ReportDefinition, School
from app.reports.output import to_html, to_xlsx
from app.reports.query import (
    RELATIVE_PERIODS,
    Compiler,
    ReportQuery,
    describe_fields,
    reportable_entities,
    run_report,
)
from app.sync.registry import ENTITY_PERMISSIONS
from app.sync.service import Forbidden, NotFound

from .deps import WorkspaceContext, workspace_context

router = APIRouter(prefix="/reports", tags=["reports"])

MIME_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NOTICE_EN = "Report figures come from the records entered in this workspace; verify before official use."
NOTICE_GU = "અહેવાલના આંકડા આ કાર્યક્ષેત્રમાં નોંધાયેલી વિગતો પરથી છે; સત્તાવાર ઉપયોગ પહેલાં ચકાસો."


def _query(definition: dict | ReportQuery) -> ReportQuery:
    if isinstance(definition, ReportQuery):
        return definition
    try:
        return ReportQuery.model_validate(definition)
    except ValidationError as exc:
        raise HTTPException(422, detail={"code": "invalid_report", "errors": exc.errors(include_url=False)}) from exc


# ------------------------------------------------------------------ meta --
@router.get("/meta")
def meta(ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("report.read")
    svc = ctx.records
    entities = reportable_entities(svc)
    for e in entities:
        e["fields"] = describe_fields(svc, e["entity"])
    return {
        "entities": entities,
        "operators": ["eq", "ne", "lt", "lte", "gt", "gte", "between", "in", "not_in", "contains", "starts_with"]
        + ["is_empty", "not_empty", "relative"],
        "relative_periods": RELATIVE_PERIODS,
        "aggregates": ["count", "sum", "avg", "min", "max"],
        "can_design": ctx.actor.can("report.design"),
        "can_see_sensitive": ctx.actor.can("employee.sensitive.read"),
    }


# ------------------------------------------------------------------- run --
class RunIn(BaseModel):
    query: dict | None = None
    report_id: uuid.UUID | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    as_of: dt.date | None = None  # "today" for relative periods (defaults to the real date)


def _load_visible(ctx: WorkspaceContext, report_id) -> ReportDefinition:
    rep = ctx.records.get("report_definition", report_id)
    if not rep.shared and rep.owner_id != ctx.user.id:
        raise NotFound("report_definition not found")
    return rep


def _resolve(ctx: WorkspaceContext, body: RunIn) -> tuple[ReportQuery, ReportDefinition | None]:
    ctx.require("report.read")
    if body.report_id:
        rep = _load_visible(ctx, body.report_id)
        return _query(rep.definition), rep
    if body.query is None:
        raise HTTPException(422, "Give a query or a report_id")
    return _query(body.query), None


def _run(ctx: WorkspaceContext, body: RunIn) -> tuple[dict, ReportDefinition | None]:
    q, rep = _resolve(ctx, body)
    result = run_report(ctx.records, q, body.params, body.as_of)
    result.update(notice_en=NOTICE_EN, notice_gu=NOTICE_GU)
    if rep is not None:
        result["report"] = {"id": str(rep.id), "name_en": rep.name_en, "name_gu": rep.name_gu}
    return result, rep


@router.post("/run")
def run(body: RunIn, ctx: WorkspaceContext = Depends(workspace_context)):
    result, _ = _run(ctx, body)
    return result


class ExportIn(RunIn):
    format: Literal["xlsx", "pdf", "html"] = "xlsx"
    lang: Literal["gu", "en"] = "gu"
    title: str | None = Field(None, max_length=200)


@router.post("/export")
def export(body: ExportIn, ctx: WorkspaceContext = Depends(workspace_context)):
    result, rep = _run(ctx, body)
    title = body.title or (
        ((rep.name_gu if body.lang == "gu" else None) or rep.name_en)
        if rep
        else (result["entity_label_gu"] if body.lang == "gu" else result["entity_label_en"])
    )
    ctx.records.audit(
        "report.export",
        "report_definition" if rep else None,
        rep.id if rep else None,
        {"entity": result["entity"], "format": body.format, "rows": result["total_rows"]},
    )
    ctx.commit()
    safe = re.sub(r"[^A-Za-z0-9_-]+", "-", rep.name_en if rep else result["entity"]).strip("-")[:60] or "report"
    if body.format == "xlsx":
        content = to_xlsx(result, title=title, lang=body.lang)
        return Response(
            content, media_type=MIME_XLSX, headers={"Content-Disposition": f'attachment; filename="{safe}.xlsx"'}
        )
    html = to_html(result, title=title, lang=body.lang)
    if body.format == "html":
        return Response(html, media_type="text/html; charset=utf-8")
    from app.documents.pdf_renderer import html_to_pdf

    try:
        content = html_to_pdf(html)
    except Exception as exc:  # Chromium missing or failed
        raise HTTPException(503, f"PDF output is not available on this server: {exc}") from exc
    return Response(
        content, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{safe}.pdf"'}
    )


# ----------------------------------------------------------- saved reports --
class SavedIn(BaseModel):
    name_en: str = Field(min_length=1, max_length=200)
    name_gu: str | None = Field(None, max_length=200)
    description: str | None = Field(None, max_length=2000)
    shared: bool = False
    definition: dict


class SavedPatch(BaseModel):
    name_en: str | None = Field(None, min_length=1, max_length=200)
    name_gu: str | None = Field(None, max_length=200)
    description: str | None = Field(None, max_length=2000)
    shared: bool | None = None
    definition: dict | None = None
    expected_version: int | None = None


def _view(ctx: WorkspaceContext, rep: ReportDefinition) -> dict:
    d = ctx.records.to_dict("report_definition", rep)
    d["is_mine"] = rep.owner_id == ctx.user.id
    d["can_run"] = ctx.actor.can(ENTITY_PERMISSIONS.get(rep.entity, ("report.read",))[0])
    return d


def _validated(ctx: WorkspaceContext, definition: dict) -> ReportQuery:
    q = _query(definition)
    Compiler(ctx.records, q)  # field whitelist, relations and permissions are checked when saving
    return q


def _owned(ctx: WorkspaceContext, report_id) -> ReportDefinition:
    rep = _load_visible(ctx, report_id)
    if rep.owner_id != ctx.user.id and ctx.membership.role not in ("owner", "admin"):
        raise Forbidden("Only the person who created this report can change it")
    return rep


@router.get("/saved")
def list_saved(ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("report.read")
    stmt = ctx.records.query("report_definition").where(
        or_(ReportDefinition.shared.is_(True), ReportDefinition.owner_id == ctx.user.id)
    )
    return [_view(ctx, r) for r in ctx.db.scalars(stmt.order_by(ReportDefinition.name_en))]


@router.post("/saved", status_code=201)
def create_saved(body: SavedIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("report.design")
    q = _validated(ctx, body.definition)
    rep = ctx.records.create(
        "report_definition",
        {
            "name_en": body.name_en,
            "name_gu": body.name_gu,
            "description": body.description,
            "shared": body.shared,
            "entity": q.entity,
            "definition": q.model_dump(mode="json", exclude_none=True),
            "owner_id": str(ctx.user.id),
        },
    )
    ctx.commit()
    return _view(ctx, rep)


@router.get("/saved/{report_id}")
def get_saved(report_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("report.read")
    return _view(ctx, _load_visible(ctx, report_id))


@router.patch("/saved/{report_id}")
def update_saved(report_id: uuid.UUID, body: SavedPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("report.design")
    rep = _owned(ctx, report_id)
    fields = body.model_dump(exclude_unset=True, exclude={"expected_version", "definition"})
    if body.definition is not None:
        q = _validated(ctx, body.definition)
        fields["definition"] = q.model_dump(mode="json", exclude_none=True)
        fields["entity"] = q.entity
    rep = ctx.records.update("report_definition", rep.id, fields, expected_version=body.expected_version)
    ctx.commit()
    return _view(ctx, rep)


@router.delete("/saved/{report_id}", status_code=204)
def delete_saved(report_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("report.design")
    rep = _owned(ctx, report_id)
    ctx.records.delete("report_definition", rep.id)
    ctx.commit()


# ---------------------------------------------------------------- search --
@router.get("/search")
def search(q: str = Query(min_length=1, max_length=100), ctx: WorkspaceContext = Depends(workspace_context)):
    """Find employees, schools and forms by Gujarati or English name (or code)."""
    svc = ctx.records
    like = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    out = []
    if ctx.actor.can("employee.read"):
        stmt = svc.query("employee").where(
            or_(
                Employee.name_en.ilike(like, escape="\\"),
                Employee.name_gu.ilike(like, escape="\\"),
                Employee.employee_code.ilike(like, escape="\\"),
            )
        )
        for e in ctx.db.scalars(stmt.order_by(Employee.name_en).limit(10)):
            out.append(
                {
                    "entity": "employee",
                    "id": str(e.id),
                    "title_en": e.name_en,
                    "title_gu": e.name_gu,
                    "subtitle": " · ".join(x for x in (e.employee_code, e.designation) if x),
                }
            )
    if ctx.actor.can("school.read"):
        stmt = svc.query("school").where(
            or_(
                School.name_en.ilike(like, escape="\\"),
                School.name_gu.ilike(like, escape="\\"),
                School.udise_code.ilike(like, escape="\\"),
            )
        )
        if ctx.actor.school_ids is not None:
            stmt = stmt.where(School.id.in_([uuid.UUID(str(x)) for x in ctx.actor.school_ids]))
        for s in ctx.db.scalars(stmt.order_by(School.name_en).limit(10)):
            out.append(
                {
                    "entity": "school",
                    "id": str(s.id),
                    "title_en": s.name_en,
                    "title_gu": s.name_gu,
                    "subtitle": s.udise_code or "",
                }
            )
    if ctx.actor.can("form.read"):
        stmt = svc.query("form_definition").where(
            or_(FormDefinition.title_en.ilike(like, escape="\\"), FormDefinition.title_gu.ilike(like, escape="\\"))
        )
        for f in ctx.db.scalars(stmt.order_by(FormDefinition.title_en).limit(10)):
            out.append(
                {
                    "entity": "form_definition",
                    "id": str(f.id),
                    "title_en": f.title_en,
                    "title_gu": f.title_gu,
                    "subtitle": f.key,
                }
            )
    if ctx.actor.can("report.read"):
        stmt = svc.query("report_definition").where(
            or_(ReportDefinition.shared.is_(True), ReportDefinition.owner_id == ctx.user.id),
            or_(ReportDefinition.name_en.ilike(like, escape="\\"), ReportDefinition.name_gu.ilike(like, escape="\\")),
        )
        for r in ctx.db.scalars(stmt.order_by(ReportDefinition.name_en).limit(10)):
            out.append(
                {
                    "entity": "report_definition",
                    "id": str(r.id),
                    "title_en": r.name_en,
                    "title_gu": r.name_gu,
                    "subtitle": "",
                }
            )
    return {"query": q, "results": out}
