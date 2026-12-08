"""Document management (Part 17): uploads with versioning, previews, links to records
(service-book attachments), retention policies and the past-retention report."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from app.core.db import utcnow
from app.core.storage import get_storage
from app.files.blobs import SHA256_RE, blob_key
from app.files.retention import Rule, past_retention
from app.files.validation import INLINE, UploadRejected, check_upload, content_disposition
from app.models import DocumentRecord, DocumentVersion, RetentionPolicy, ServiceEvent, StoredFile
from app.sync.service import Forbidden, NotFound, ServiceError

from .deps import WorkspaceContext, workspace_context

router = APIRouter(prefix="/files", tags=["files"])
SAMPLE = Path(__file__).resolve().parent.parent / "files" / "packs" / "retention_sample.json"
CATEGORY = "^[a-z][a-z0-9_]{0,62}$"
# Records a document can be attached to.
LINKABLE = ("employee", "service_event", "pension_case", "leave_application", "school")
DEFAULT_CATEGORIES = (
    "service_book",
    "appointment_order",
    "pension_case",
    "leave_application",
    "salary_bill",
    "correspondence",
    "certificate",
    "other",
)


def _error(status: int, code: str, message: str) -> ServiceError:
    exc = ServiceError(message, code=code)
    exc.status = status
    return exc


_REJECT_STATUS = {"file_too_large": 413, "file_type_not_allowed": 415}


async def _read_upload(ctx: WorkspaceContext, upload: UploadFile) -> tuple[bytes, str, str]:
    """Read at most max+1 bytes, then validate. Returns (data, mime, safe_name)."""
    limit = ctx.settings.file_max_bytes
    buf = bytearray()
    while chunk := await upload.read(1024 * 1024):
        buf += chunk
        if len(buf) > limit:
            break
    try:
        mime, name = check_upload(
            bytes(buf), upload.filename, max_bytes=limit, allowed=list(ctx.settings.file_allowed_mime)
        )
    except UploadRejected as exc:
        raise _error(_REJECT_STATUS.get(exc.code, 422), exc.code, exc.message) from exc
    return bytes(buf), mime, name


def _blob_key(ctx: WorkspaceContext, sha: str) -> str:
    # content-addressed per tenant: identical bytes are stored once per tenant
    return blob_key(ctx.tenant_id, sha)


def _store(ctx: WorkspaceContext, data: bytes, mime: str, name: str) -> StoredFile:
    """Save bytes (deduplicated by SHA-256) and return the workspace's StoredFile row."""
    ctx.require("file.write")
    sha = hashlib.sha256(data).hexdigest()
    storage = get_storage(ctx.settings)
    existing = ctx.db.scalars(select(StoredFile).where(StoredFile.sha256 == sha)).first()
    key = existing.storage_key if existing is not None else _blob_key(ctx, sha)
    if not storage.exists(key):
        storage.put(key, data)
    if existing is not None:
        return existing
    return ctx.records.create(
        "stored_file",
        {
            "sha256": sha,
            "size_bytes": len(data),
            "mime_type": mime,
            "original_name": name,
            "storage_key": key,
            "storage_driver": getattr(storage, "name", "local"),
        },
    )


def _file_view(f: StoredFile | None) -> dict | None:
    if f is None:
        return None
    return {
        "id": str(f.id),
        "sha256": f.sha256,
        "size_bytes": f.size_bytes,
        "mime_type": f.mime_type,
        "original_name": f.original_name,
        "inline": f.mime_type in INLINE,
    }


def _check_link(ctx: WorkspaceContext, entity: str | None, record_id) -> None:
    """The linked record must exist and be visible to this user (permission, school scope)."""
    if entity is None and record_id is None:
        return
    if entity not in LINKABLE or record_id is None:
        raise _error(422, "invalid_link", f"Link needs linked_entity (one of {', '.join(LINKABLE)}) and linked_id")
    ctx.records.get(entity, record_id)


def _visible(ctx: WorkspaceContext, doc: DocumentRecord) -> bool:
    if doc.linked_entity is None:
        return True
    try:
        _check_link(ctx, doc.linked_entity, doc.linked_id)
    except (NotFound, Forbidden, ServiceError):
        return False
    return True


def _get_doc(ctx: WorkspaceContext, doc_id) -> DocumentRecord:
    doc = ctx.records.get("document_record", doc_id)
    if not _visible(ctx, doc):
        raise NotFound("document_record not found")
    return doc


def _doc_view(ctx: WorkspaceContext, doc: DocumentRecord, files: dict | None = None) -> dict:
    d = ctx.records.to_dict("document_record", doc)
    f = (files or {}).get(doc.current_file_id) if files is not None else None
    if f is None and doc.current_file_id is not None:
        f = ctx.db.get(StoredFile, doc.current_file_id)
    d["file"] = _file_view(f)
    return d


def _duplicates(ctx: WorkspaceContext, f: StoredFile, exclude: uuid.UUID | None) -> list[dict]:
    stmt = ctx.records.query("document_record").where(
        or_(
            DocumentRecord.current_file_id == f.id,
            DocumentRecord.id.in_(select(DocumentVersion.document_id).where(DocumentVersion.file_id == f.id)),
        )
    )
    return [{"id": str(d.id), "title": d.title} for d in ctx.db.scalars(stmt) if d.id != exclude]


def _parse_tags(tags: str | None) -> list[str]:
    out: list[str] = []
    for t in (tags or "").split(","):
        t = " ".join(t.split())[:50]
        if t and t not in out:
            out.append(t)
    return out[:20]


def _uuid_or_none(value: str | None, field: str) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise _error(422, "invalid_value", f"{field} is not a valid id") from exc


def _date_or_none(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return dt.date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise _error(422, "invalid_value", "document_date must be YYYY-MM-DD") from exc


async def _create_document(
    ctx: WorkspaceContext,
    upload: UploadFile,
    *,
    title: str | None,
    category: str,
    linked_entity: str | None,
    linked_id: uuid.UUID | None,
    tags: list[str],
    description: str | None,
    document_date: str | None,
) -> dict:

    if not re.match(CATEGORY, category):
        raise _error(422, "invalid_category", "Category must be lower-case letters, digits and _")
    _check_link(ctx, linked_entity, linked_id)
    data, mime, name = await _read_upload(ctx, upload)
    f = _store(ctx, data, mime, name)
    svc = ctx.records
    doc = svc.create(
        "document_record",
        {
            "title": (title or name)[:300],
            "category": category,
            "description": description,
            "linked_entity": linked_entity,
            "linked_id": str(linked_id) if linked_id else None,
            "tags": tags,
            "document_date": document_date,
            "current_version": 1,
            "current_file_id": str(f.id),
        },
    )
    ver = svc.create(
        "document_version",
        {
            "document_id": str(doc.id),
            "version_no": 1,
            "file_id": str(f.id),
            "original_name": name,
            "uploaded_by": str(ctx.user.id),
        },
    )
    svc.audit("file.upload", "document_record", doc.id, {"sha256": f.sha256, "version": 1, "mime": mime})
    return {
        "document": _doc_view(ctx, doc),
        "version": svc.to_dict("document_version", ver),
        "duplicates": _duplicates(ctx, f, doc.id),
    }


# ----------------------------------------------------------------- config
@router.get("/config")
def config(ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("file.read")
    cats = set(DEFAULT_CATEGORIES)
    cats |= set(ctx.db.scalars(ctx.records.query("retention_policy").with_only_columns(RetentionPolicy.category)))
    return {
        "max_bytes": ctx.settings.file_max_bytes,
        "allowed_mime": list(ctx.settings.file_allowed_mime),
        "inline_mime": sorted(INLINE),
        "linkable": list(LINKABLE),
        "categories": sorted(cats),
        "storage_driver": ctx.settings.storage_driver,
    }


# -------------------------------------------------------------- documents
@router.get("/documents")
def list_documents(
    ctx: WorkspaceContext = Depends(workspace_context),
    category: str | None = Query(None, max_length=63),
    linked_entity: str | None = Query(None, max_length=40),
    linked_id: uuid.UUID | None = None,
    tag: str | None = Query(None, max_length=50),
    q: str | None = Query(None, max_length=100),
    include_deleted: bool = False,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    svc = ctx.records
    if include_deleted:
        ctx.require("file.delete")
        stmt = select(DocumentRecord)
        ctx.require("file.read")
    else:
        stmt = svc.query("document_record")
    if category:
        stmt = stmt.where(DocumentRecord.category == category)
    if linked_entity:
        stmt = stmt.where(DocumentRecord.linked_entity == linked_entity)
    if linked_id:
        stmt = stmt.where(DocumentRecord.linked_id == linked_id)
    if q:
        stmt = stmt.where(DocumentRecord.title.ilike(f"%{q}%"))
    docs = ctx.db.scalars(
        stmt.order_by(DocumentRecord.updated_at.desc()).limit(limit if not tag else 2000).offset(offset)
    ).all()
    if tag:
        docs = [d for d in docs if tag in (d.tags or [])][:limit]
    docs = [d for d in docs if _visible(ctx, d)]
    ids = {d.current_file_id for d in docs if d.current_file_id}
    files = {f.id: f for f in ctx.db.scalars(select(StoredFile).where(StoredFile.id.in_(ids)))} if ids else {}
    return [_doc_view(ctx, d, files) for d in docs]


@router.post("/documents", status_code=201)
async def upload_document(
    file: UploadFile = File(...),
    title: str | None = Form(None, max_length=300),
    category: str = Form("other"),
    linked_entity: str | None = Form(None),
    linked_id: str | None = Form(None),
    tags: str | None = Form(None, max_length=1000),
    description: str | None = Form(None, max_length=5000),
    document_date: str | None = Form(None),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    out = await _create_document(
        ctx,
        file,
        title=title,
        category=category,
        linked_entity=linked_entity or None,
        linked_id=_uuid_or_none(linked_id, "linked_id"),
        tags=_parse_tags(tags),
        description=description,
        document_date=_date_or_none(document_date),
    )
    ctx.commit()
    return out


@router.get("/documents/{doc_id}")
def get_document(doc_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    doc = _get_doc(ctx, doc_id)
    versions = ctx.db.scalars(
        svc.query("document_version")
        .where(DocumentVersion.document_id == doc.id)
        .order_by(DocumentVersion.version_no.desc())
    ).all()
    fids = {v.file_id for v in versions}
    files = {f.id: f for f in ctx.db.scalars(select(StoredFile).where(StoredFile.id.in_(fids)))} if fids else {}
    return {
        "document": _doc_view(ctx, doc, files),
        "versions": [svc.to_dict("document_version", v) | {"file": _file_view(files.get(v.file_id))} for v in versions],
    }


class DocumentPatch(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    category: str | None = Field(None, pattern=CATEGORY)
    description: str | None = Field(None, max_length=5000)
    linked_entity: str | None = None
    linked_id: uuid.UUID | None = None
    tags: list[str] | None = Field(None, max_length=20)
    document_date: dt.date | None = None
    expected_version: int | None = None


@router.patch("/documents/{doc_id}")
def update_document(doc_id: uuid.UUID, body: DocumentPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    doc = _get_doc(ctx, doc_id)
    fields = body.model_dump(mode="json", exclude_unset=True)
    expected = fields.pop("expected_version", None)
    if "linked_entity" in fields or "linked_id" in fields:
        _check_link(ctx, fields.get("linked_entity", doc.linked_entity), fields.get("linked_id", doc.linked_id))
    if "tags" in fields:
        fields["tags"] = _parse_tags(",".join(fields["tags"] or []))
    doc = ctx.records.update("document_record", doc.id, fields, expected_version=expected)
    ctx.commit()
    return _doc_view(ctx, doc)


@router.post("/documents/{doc_id}/versions", status_code=201)
async def upload_version(
    doc_id: uuid.UUID,
    file: UploadFile = File(...),
    note: str | None = Form(None, max_length=2000),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    svc = ctx.records
    doc = _get_doc(ctx, doc_id)
    data, mime, name = await _read_upload(ctx, file)
    f = _store(ctx, data, mime, name)
    n = doc.current_version + 1
    ver = svc.create(
        "document_version",
        {
            "document_id": str(doc.id),
            "version_no": n,
            "file_id": str(f.id),
            "original_name": name,
            "note": note,
            "uploaded_by": str(ctx.user.id),
        },
    )
    doc = svc.update("document_record", doc.id, {"current_version": n, "current_file_id": str(f.id)})
    svc.audit("file.new_version", "document_record", doc.id, {"sha256": f.sha256, "version": n, "mime": mime})
    ctx.commit()
    return {
        "document": _doc_view(ctx, doc),
        "version": svc.to_dict("document_version", ver),
        "duplicates": _duplicates(ctx, f, doc.id),
    }


def _serve(ctx: WorkspaceContext, doc_id: uuid.UUID, version: int | None, *, inline: bool) -> Response:
    ctx.require("file.read")
    doc = _get_doc(ctx, doc_id)
    v = ctx.db.scalars(
        ctx.records.query("document_version").where(
            DocumentVersion.document_id == doc.id, DocumentVersion.version_no == (version or doc.current_version)
        )
    ).first()
    if v is None:
        raise NotFound("Version not found")
    f = ctx.db.get(StoredFile, v.file_id)
    storage = get_storage(ctx.settings)
    if f is None or not storage.exists(f.storage_key):
        raise _error(404, "file_content_missing", "The file's content is not available on this server yet")
    data = storage.get(f.storage_key)
    if hashlib.sha256(data).hexdigest() != f.sha256:
        raise _error(500, "file_integrity", "Stored file does not match its checksum")
    show_inline = inline and f.mime_type in INLINE
    ctx.records.audit(
        "file.preview" if show_inline else "file.download",
        "document_record",
        doc.id,
        {"version": v.version_no, "sha256": f.sha256},
    )
    ctx.commit()
    return Response(
        data,
        media_type=f.mime_type,
        headers={
            "Content-Disposition": content_disposition("inline" if show_inline else "attachment", v.original_name),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/documents/{doc_id}/download")
def download(doc_id: uuid.UUID, version: int | None = None, ctx: WorkspaceContext = Depends(workspace_context)):
    return _serve(ctx, doc_id, version, inline=False)


@router.get("/documents/{doc_id}/preview")
def preview(doc_id: uuid.UUID, version: int | None = None, ctx: WorkspaceContext = Depends(workspace_context)):
    """Images and PDFs inline; any other type is sent as a download."""
    return _serve(ctx, doc_id, version, inline=True)


class DeleteIn(BaseModel):
    reason: str = Field(min_length=5, max_length=2000)


@router.post("/documents/{doc_id}/delete")
def delete_document(doc_id: uuid.UUID, body: DeleteIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Soft delete: the record is tombstoned, versions and bytes are kept, and the reason is audited."""
    ctx.require("file.delete")
    svc = ctx.records
    doc = _get_doc(ctx, doc_id)
    svc.update("document_record", doc.id, {"deletion_reason": body.reason})
    svc.delete("document_record", doc.id)
    svc.audit(
        "file.soft_delete",
        "document_record",
        doc.id,
        {"reason": body.reason, "title": doc.title, "category": doc.category, "versions": doc.current_version},
    )
    ctx.commit()
    return {"id": str(doc.id), "deleted": True}


# ------------------------------------------------- service-book attachments
def _event(ctx: WorkspaceContext, event_id: uuid.UUID) -> ServiceEvent:
    ev = ctx.records.get("service_event", event_id)
    ctx.records.get("employee", ev.employee_id)  # school scope of the employee
    return ev


@router.get("/service-events/{event_id}/attachments")
def list_event_attachments(event_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    ev = _event(ctx, event_id)
    ids = [_uuid_or_none(str(x), "attachment") for x in (ev.attachment_file_ids or [])]
    stmt = ctx.records.query("document_record").where(
        or_(
            (DocumentRecord.linked_entity == "service_event") & (DocumentRecord.linked_id == ev.id),
            DocumentRecord.id.in_([i for i in ids if i]),
        )
    )
    docs = ctx.db.scalars(stmt.order_by(DocumentRecord.created_at)).all()
    return [_doc_view(ctx, d) for d in docs]


@router.post("/service-events/{event_id}/attachments", status_code=201)
async def add_event_attachment(
    event_id: uuid.UUID,
    file: UploadFile = File(...),
    title: str | None = Form(None, max_length=300),
    category: str = Form("service_book"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    """Upload a document linked to a service-book entry and list it in the entry's attachments."""
    ctx.require("service.write")
    ev = _event(ctx, event_id)
    out = await _create_document(
        ctx,
        file,
        title=title,
        category=category,
        linked_entity="service_event",
        linked_id=ev.id,
        tags=[],
        description=None,
        document_date=ev.order_date.isoformat() if ev.order_date else ev.effective_date.isoformat(),
    )
    ids = [str(x) for x in (ev.attachment_file_ids or [])] + [out["document"]["id"]]
    ctx.records.update("service_event", ev.id, {"attachment_file_ids": ids})
    ctx.commit()
    return out


# -------------------------------------------------------------- retention
class PolicyIn(BaseModel):
    category: str = Field(pattern=CATEGORY)
    label_en: str = Field(max_length=300)
    label_gu: str | None = Field(None, max_length=300)
    keep_years: int | None = Field(None, ge=0, le=200)
    reference: str | None = Field(None, max_length=300)
    note: str | None = Field(None, max_length=2000)


class PolicyPatch(BaseModel):
    label_en: str | None = Field(None, max_length=300)
    label_gu: str | None = Field(None, max_length=300)
    keep_years: int | None = Field(None, ge=0, le=200)
    reference: str | None = Field(None, max_length=300)
    note: str | None = Field(None, max_length=2000)
    expected_version: int | None = None


@router.get("/retention/policies")
def list_policies(ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    rows = ctx.db.scalars(
        svc.query("retention_policy").order_by(RetentionPolicy.category, RetentionPolicy.created_at.desc())
    )
    return [svc.to_dict("retention_policy", p) for p in rows]


@router.post("/retention/policies", status_code=201)
def create_policy(body: PolicyIn, ctx: WorkspaceContext = Depends(workspace_context)):
    p = ctx.records.create("retention_policy", {**body.model_dump(mode="json"), "status": "draft"})
    ctx.commit()
    return ctx.records.to_dict("retention_policy", p)


@router.post("/retention/policies/import-sample", status_code=201)
def import_sample(ctx: WorkspaceContext = Depends(workspace_context)):
    """Create the sample schedule as drafts (every value is marked VERIFY) for categories
    that have no draft or approved policy yet."""
    svc = ctx.records
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    have = set(
        ctx.db.scalars(
            svc.query("retention_policy")
            .where(RetentionPolicy.status.in_(["draft", "approved"]))
            .with_only_columns(RetentionPolicy.category)
        )
    )
    created = []
    for item in data["policies"]:
        if item["category"] in have:
            continue
        created.append(svc.create("retention_policy", {**item, "status": "draft"}))
    svc.audit("retention_policy.import_sample", "retention_policy", None, {"created": len(created)})
    ctx.commit()
    return [svc.to_dict("retention_policy", p) for p in created]


@router.patch("/retention/policies/{policy_id}")
def update_policy(policy_id: uuid.UUID, body: PolicyPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    fields = body.model_dump(mode="json", exclude_unset=True)
    expected = fields.pop("expected_version", None)
    p = ctx.records.update("retention_policy", policy_id, fields, expected_version=expected)
    ctx.commit()
    return ctx.records.to_dict("retention_policy", p)


class NoteIn(BaseModel):
    note: str = Field(min_length=5, max_length=2000)


@router.post("/retention/policies/{policy_id}/approve")
def approve_policy(policy_id: uuid.UUID, body: NoteIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Maker-checker: approved by someone other than the last editor (an owner may
    self-approve; recorded). The category's previously approved policy is retired."""
    ctx.require("file.retention.manage")
    svc = ctx.records
    p = svc.get("retention_policy", policy_id)
    if p.status != "draft":
        raise Forbidden(f"Only a draft can be approved (this policy is {p.status})")
    self_approved = p.updated_by == ctx.user.id
    if self_approved and ctx.membership.role != "owner":
        raise Forbidden("A retention policy must be approved by someone other than its last editor")
    for old in ctx.db.scalars(
        svc.query("retention_policy").where(
            RetentionPolicy.category == p.category, RetentionPolicy.status == "approved"
        )
    ).all():
        svc.update("retention_policy", old.id, {"status": "retired"}, unlock=True)
    p = svc.update(
        "retention_policy",
        p.id,
        {
            "status": "approved",
            "approved_by": str(ctx.user.id),
            "approved_at": utcnow().isoformat(),
            "approval_note": body.note,
        },
    )
    svc.audit(
        "retention_policy.approve",
        "retention_policy",
        p.id,
        {"self_approved": self_approved, "note": body.note, "category": p.category, "keep_years": p.keep_years},
    )
    ctx.commit()
    return svc.to_dict("retention_policy", p)


@router.get("/retention/report")
def retention_report(as_of: dt.date | None = None, ctx: WorkspaceContext = Depends(workspace_context)):
    """Documents kept past their category's approved retention period. Report only:
    deletion is a separate, deliberate, audited action."""
    ctx.require("file.read")
    svc = ctx.records
    rules = {
        p.category: Rule(p.category, p.keep_years, str(p.id))
        for p in ctx.db.scalars(
            svc.query("retention_policy")
            .where(RetentionPolicy.status == "approved")
            .order_by(RetentionPolicy.approved_at)
        )
    }
    docs = [
        {
            "id": str(d.id),
            "title": d.title,
            "category": d.category,
            "linked_entity": d.linked_entity,
            "linked_id": str(d.linked_id) if d.linked_id else None,
            "document_date": d.document_date,
            "created_at": d.created_at.date(),
        }
        for d in ctx.db.scalars(svc.query("document_record"))
        if _visible(ctx, d)
    ]
    return past_retention(docs, rules, as_of or dt.date.today())


# ------------------------------------------------- blob content for sync nodes
# Desktop/offline nodes sync file *metadata* (stored_file rows) through /sync; the bytes
# travel through these endpoints. Blobs are content-addressed (SHA-256) per tenant, so
# uploads are idempotent and verified against their name.
class BlobQuery(BaseModel):
    sha256: list[str] = Field(max_length=500)


def _check_sha(sha: str) -> str:
    if not SHA256_RE.match(sha):
        raise _error(422, "invalid_sha256", "sha256 must be 64 lower-case hex characters")
    return sha


@router.post("/blobs/missing")
def missing_blobs(body: BlobQuery, ctx: WorkspaceContext = Depends(workspace_context)):
    """Which of these blobs the server does not hold yet (a node uploads only those)."""
    ctx.require("file.write")
    storage = get_storage(ctx.settings)
    shas = sorted({_check_sha(x) for x in body.sha256})
    return {"missing": [x for x in shas if not storage.exists(_blob_key(ctx, x))]}


@router.put("/blobs/{sha256}")
async def put_blob(sha256: str, request: Request, ctx: WorkspaceContext = Depends(workspace_context)):
    """Upload the bytes of a file created on a node, before its stored_file row is pushed.
    The body must hash to ``sha256``; size and type checks are those of a normal upload.
    Repeating the upload is harmless."""
    ctx.require("file.write")
    _check_sha(sha256)
    storage = get_storage(ctx.settings)
    key = _blob_key(ctx, sha256)
    limit = ctx.settings.file_max_bytes
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            raise _error(413, "file_too_large", f"File is larger than {limit // (1024 * 1024)} MB")
    data = bytes(buf)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise _error(422, "checksum_mismatch", "The uploaded bytes do not match the sha256 in the address")
    name = request.headers.get("x-file-name") or "file"
    try:
        mime, _ = check_upload(data, name, max_bytes=limit, allowed=list(ctx.settings.file_allowed_mime))
    except UploadRejected as exc:
        raise _error(_REJECT_STATUS.get(exc.code, 422), exc.code, exc.message) from exc
    if storage.exists(key):
        return {"sha256": sha256, "created": False, "mime_type": mime}
    storage.put(key, data)
    ctx.records.audit("file.blob_upload", "stored_file", None, {"sha256": sha256, "mime": mime, "size": len(data)})
    ctx.commit()
    return {"sha256": sha256, "created": True, "mime_type": mime}


def _blob_visible(ctx: WorkspaceContext, f: StoredFile) -> bool:
    """A blob may be fetched when a document the user can see uses it, or when no
    document uses it yet and the user uploaded it or is not limited to some schools."""
    docs = ctx.db.scalars(
        select(DocumentRecord).where(
            or_(
                DocumentRecord.current_file_id == f.id,
                DocumentRecord.id.in_(select(DocumentVersion.document_id).where(DocumentVersion.file_id == f.id)),
            )
        )
    ).all()
    if not docs:
        return ctx.actor.school_ids is None or f.updated_by == ctx.user.id
    return any(_visible(ctx, d) for d in docs)


@router.get("/blobs/{sha256}")
def get_blob(sha256: str, ctx: WorkspaceContext = Depends(workspace_context)):
    """Bytes of a stored file of this workspace, for a node that pulled its metadata."""
    ctx.require("file.read")
    _check_sha(sha256)
    f = ctx.db.scalars(ctx.records.query("stored_file").where(StoredFile.sha256 == sha256)).first()
    if f is None or not _blob_visible(ctx, f):
        raise NotFound("File not found")
    storage = get_storage(ctx.settings)
    if not storage.exists(f.storage_key):
        raise _error(404, "file_content_missing", "The file's content is not available on this server yet")
    data = storage.get(f.storage_key)
    if hashlib.sha256(data).hexdigest() != sha256:
        raise _error(500, "file_integrity", "Stored file does not match its checksum")
    ctx.records.audit("file.blob_download", "stored_file", f.id, {"sha256": sha256})
    ctx.commit()
    return Response(
        data,
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Content-SHA256": sha256},
    )
