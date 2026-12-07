"""Document templates, generation (DOCX/PDF), Excel export, issued-document snapshots."""

from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.storage import LocalStorage
from app.documents.docx_renderer import render_docx, template_placeholders
from app.documents.pdf_renderer import render_pdf
from app.documents.xlsx_renderer import render_xlsx
from app.forms.catalog import CATALOG
from app.models import FormSubmission, GeneratedDocument
from app.sync.registry import ENTITIES, protect

from .deps import WorkspaceContext, workspace_context
from .formulas import master_context

router = APIRouter(prefix="/documents", tags=["documents"])

MIME = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
MAX_TEMPLATE_BYTES = 10 * 1024 * 1024


def _storage(ctx: WorkspaceContext) -> LocalStorage:
    return LocalStorage(ctx.settings.storage_dir)


def _key(ctx: WorkspaceContext, kind: str, ext: str) -> str:
    return f"{ctx.tenant_id}/{ctx.workspace_id}/{kind}/{dt.date.today():%Y/%m}/{uuid.uuid4()}.{ext}"


@router.post("/templates/docx", status_code=201)
async def upload_docx_template(
    file: UploadFile = File(...),
    name_en: str = Form(...),
    name_gu: str | None = Form(None),
    entity: str | None = Form("employee"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    ctx.require("document.template")
    data = await file.read(MAX_TEMPLATE_BYTES + 1)
    if len(data) > MAX_TEMPLATE_BYTES:
        raise HTTPException(413, "Template larger than 10 MB")
    if not data.startswith(b"PK"):
        raise HTTPException(422, "Upload a .docx file")
    try:
        placeholders = template_placeholders(data)
    except Exception as exc:
        raise HTTPException(422, "Could not read the DOCX file") from exc
    key = _key(ctx, "templates", "docx")
    _storage(ctx).put(key, data)
    obj = ctx.records.create(
        "document_template", {"name_en": name_en, "name_gu": name_gu, "kind": "docx", "file_key": key, "entity": entity}
    )
    ctx.commit()
    return {
        "template": ctx.records.to_dict("document_template", obj),
        "placeholders": [{"path": p, "known": _known(p)} for p in placeholders],
    }


def _known(path: str) -> bool:
    base = path.split("[]")[0]
    return path in CATALOG or base.startswith(("form.", "extra.", "today")) or ".custom." in path or "[]" in path


class GenerateIn(BaseModel):
    template_id: uuid.UUID
    format: str = Field("docx", pattern="^(docx|pdf)$")
    employee_id: uuid.UUID | None = None
    school_id: uuid.UUID | None = None
    submission_id: uuid.UUID | None = None
    pension_case_id: uuid.UUID | None = None
    extra: dict = Field(default_factory=dict)
    title: str | None = Field(None, max_length=300)
    document_number: str | None = Field(None, max_length=100)


@router.post("/generate", status_code=201)
def generate(body: GenerateIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Render a document and store an immutable snapshot of the data it was issued with."""
    ctx.require("document.generate")
    svc = ctx.records
    tpl = svc.get("document_template", body.template_id)
    context = master_context(ctx, body.employee_id, body.school_id)
    if body.submission_id:
        sub: FormSubmission = svc.get("form_submission", body.submission_id)
        context["form"] = {**(sub.values or {}), **(sub.computed or {})}
    if body.pension_case_id:
        case = svc.get("pension_case", body.pension_case_id)
        computed = case.computed or {}
        # {{pension.pension}}, {{pension.retirement_gratuity|words}}, {{pension.rule_pack.name_gu}}, ...
        context["pension"] = {
            **(computed.get("values") or {}),
            "status": case.status,
            "verified_at": case.verified_at.isoformat() if case.verified_at else None,
            "rule_pack": computed.get("rule_pack") or {},
            "checklist": computed.get("checklist") or [],
            "notice_gu": computed.get("notice_gu"),
            "notice_en": computed.get("notice_en"),
        }
        if not body.employee_id:
            context.update(master_context(ctx, case.employee_id, body.school_id))
    context["extra"] = body.extra
    context["today"] = dt.date.today().isoformat()
    context["document_number"] = body.document_number

    if tpl.kind == "docx" and body.format == "docx":
        content, report = render_docx(_storage(ctx).get(tpl.file_key), context)
        missing = report.missing
    elif tpl.kind == "html" and body.format == "pdf":
        try:
            content = render_pdf(tpl.html or "", context, page=tpl.page)
        except Exception as exc:  # jinja undefined variables etc.
            raise HTTPException(422, f"Template error: {exc}") from exc
        missing = []
    else:
        raise HTTPException(422, f"A {tpl.kind} template cannot produce {body.format}")

    key = _key(ctx, "generated", body.format)
    digest = _storage(ctx).put(key, content)
    snapshot = dict(context)
    if "employee" in snapshot:  # sensitive values encrypted inside the stored snapshot
        snapshot["employee"] = protect(ENTITIES["employee"], snapshot["employee"])
    doc = GeneratedDocument(
        template_id=tpl.id,
        template_version=tpl.version,
        employee_id=body.employee_id or (case.employee_id if body.pension_case_id else None),
        format=body.format,
        title=body.title or tpl.name_en,
        data_snapshot=snapshot,
        file_key=key,
        sha256=digest,
        document_number=body.document_number,
        created_by=ctx.user.id,
    )
    ctx.db.add(doc)
    ctx.db.flush()
    svc.audit(
        "document.generate", "document", doc.id, {"template_id": str(tpl.id), "format": body.format, "sha256": digest}
    )
    ctx.commit()
    return {
        "id": str(doc.id),
        "sha256": digest,
        "missing_fields": missing,
        "download_url": f"/api/v1/documents/generated/{doc.id}/download",
    }


@router.get("/generated")
def list_generated(employee_id: uuid.UUID | None = None, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("document.generate")
    stmt = select(GeneratedDocument).order_by(GeneratedDocument.created_at.desc()).limit(200)
    if employee_id:
        stmt = stmt.where(GeneratedDocument.employee_id == employee_id)
    return [
        {
            "id": str(d.id),
            "title": d.title,
            "format": d.format,
            "sha256": d.sha256,
            "document_number": d.document_number,
            "created_at": d.created_at.isoformat(),
        }
        for d in ctx.db.scalars(stmt)
    ]


@router.get("/generated/{doc_id}/download")
def download(doc_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("document.generate")
    d = ctx.db.get(GeneratedDocument, doc_id)
    if d is None:
        raise HTTPException(404, "Document not found")
    ctx.records.audit("document.download", "document", d.id)
    ctx.commit()
    return Response(
        _storage(ctx).get(d.file_key),
        media_type=MIME[d.format],
        headers={
            "Content-Disposition": f'attachment; filename="document-{d.id}.{d.format}"',
            "Cache-Control": "no-store",
        },
    )


class ExportIn(BaseModel):
    entity: str = "employee"
    columns: list[str] = Field(min_length=1, max_length=60)
    lang: str = Field("gu", pattern="^(gu|en)$")
    title: str | None = None
    totals: list[str] | None = None


@router.post("/export/xlsx")
def export_xlsx(body: ExportIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("document.generate")
    if body.entity not in ENTITIES:
        raise HTTPException(422, "Unknown entity")
    svc = ctx.records
    rows = [svc.to_dict(body.entity, r) for r in ctx.db.scalars(svc.query(body.entity).limit(20000))]
    cols = []
    for c in body.columns:
        meta = CATALOG.get(f"{body.entity}.{c}")
        cols.append(
            {
                "key": c,
                "label_en": meta.label_en if meta else c,
                "label_gu": meta.label_gu if meta else None,
                "type": meta.type if meta else "text",
            }
        )
    content = render_xlsx(cols, rows, title=body.title, lang=body.lang, totals=body.totals)
    svc.audit("export.xlsx", body.entity, None, {"columns": body.columns, "rows": len(rows)})
    ctx.commit()
    return Response(
        content,
        media_type=MIME["xlsx"],
        headers={"Content-Disposition": f'attachment; filename="{body.entity}-export.xlsx"'},
    )
