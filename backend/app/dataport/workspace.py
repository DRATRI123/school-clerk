"""Workspace export (one ZIP) and restore into an empty workspace.

Export layout::

    manifest.json              format, schema revision + fingerprint, counts, SHA-256 of every member
    entities/<entity>.jsonl    one JSON object per record (tombstones included), the registry
                               serialisation with sensitive fields still encrypted (Fernet)
    files/<sha256>             the bytes of every stored file the server holds

Restore refuses anything it cannot verify: an unknown format, another schema, a member
whose checksum differs from the manifest, a member the manifest does not list, a blob
whose bytes do not hash to its name, an encryption key that cannot read the sensitive
values, and a target workspace that already holds data. Record ids are re-derived for
the target workspace (``uuid5(target_workspace, old_id)``), references between records
(foreign keys and ids inside JSON values) are rewritten the same way, and versions,
dates, statuses, approvals and register numbers are kept exactly as exported.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import uuid
import zipfile
from typing import IO

from sqlalchemy import select

from app.core import crypto
from app.core.db import Base, utcnow
from app.core.storage import get_storage
from app.files.blobs import SHA256_RE, blob_key
from app.models import StoredFile
from app.sync.registry import ENTITIES, SYSTEM_FIELDS, from_json, protect, reveal, serialize
from app.sync.service import RecordService, ServiceError

from .schema import schema_fingerprint, schema_revision

FORMAT = "scp-workspace-export"
FORMAT_VERSION = 1
KEY_CHECK = "scp-export-key-check"
MANIFEST = "manifest.json"
MAX_MANIFEST_BYTES = 20 * 1024 * 1024
MAX_MEMBERS = 200_000

NOTICE_EN = (
    "This export holds the workspace's records and files. Aadhaar, PAN and bank account numbers stay "
    "encrypted with this server's field-encryption key: a restore needs the same key. Keep the file safe: "
    "it contains personal data protected under the DPDP Act, 2023."
)
NOTICE_GU = (
    "આ નિકાસમાં કાર્યક્ષેત્રના રેકર્ડ અને ફાઇલો છે. આધાર, PAN અને બેંક ખાતા નંબર આ સર્વરની એન્ક્રિપ્શન કી વડે "
    "એન્ક્રિપ્ટ રહે છે: પુનઃસ્થાપન માટે એ જ કી જોઈએ. ફાઇલ સુરક્ષિત રાખો: તેમાં DPDP અધિનિયમ, 2023 હેઠળ "
    "સુરક્ષિત વ્યક્તિગત માહિતી છે."
)


class RestoreRefused(ServiceError):
    status = 422
    code = "invalid_export"

    def __init__(self, message: str, *, code: str | None = None, status: int | None = None, details=None):
        super().__init__(message, code=code, details=details)
        if status:
            self.status = status


def table_order() -> list[str]:
    """Registered entities in foreign-key order (parents first)."""
    by_table = {spec.model.__table__.name: name for name, spec in ENTITIES.items()}
    return [by_table[t.name] for t in Base.metadata.sorted_tables if t.name in by_table]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sign(secret: str, manifest: dict) -> str:
    body = json.dumps({k: v for k, v in manifest.items() if k != "signature"}, sort_keys=True).encode()
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _record_line(spec, obj) -> dict:
    data = protect(spec, serialize(spec, obj))  # sensitive values stay encrypted
    data["created_at"] = obj.created_at.isoformat() if obj.created_at else None
    data["updated_by"] = str(obj.updated_by) if obj.updated_by else None
    return data


# ------------------------------------------------------------------ export --
def export_workspace(svc: RecordService, settings, *, workspace_name: str, out: IO[bytes]) -> dict:
    """Write the ZIP to ``out`` and return the manifest. The caller checks that the actor
    is the owner; every row of the workspace is exported (deleted rows and private rows
    included), whatever the owner's school scope."""
    db = svc.s
    storage = get_storage(settings)
    entities: dict[str, dict] = {}
    files: dict[str, dict] = {}
    missing: list[str] = []
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name in table_order():
            spec = ENTITIES[name]
            rows = db.scalars(select(spec.model).order_by(spec.model.created_at, spec.model.id)).all()
            lines = [json.dumps(_record_line(spec, o), ensure_ascii=False, sort_keys=True) for o in rows]
            payload = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
            path = f"entities/{name}.jsonl"
            z.writestr(path, payload)
            entities[name] = {"path": path, "count": len(rows), "sha256": _sha(payload)}
        for f in db.scalars(select(StoredFile).order_by(StoredFile.sha256)):
            if f.sha256 in files or f.sha256 in missing:
                continue
            if not storage.exists(f.storage_key):
                missing.append(f.sha256)
                continue
            data = storage.get(f.storage_key)
            if _sha(data) != f.sha256:
                raise ServiceError(f"Stored file {f.sha256[:12]}… does not match its checksum", code="file_integrity")
            path = f"files/{f.sha256}"
            z.writestr(path, data)
            files[f.sha256] = {"path": path, "size": len(data), "sha256": f.sha256}
        manifest = {
            "format": FORMAT,
            "format_version": FORMAT_VERSION,
            "schema_revision": schema_revision(),
            "schema_fingerprint": schema_fingerprint(),
            "exported_at": utcnow().isoformat(),
            "exported_by": str(svc.actor.user_id),
            "source": {
                "tenant_id": str(db.info.get("tenant_id")),
                "workspace_id": str(db.info.get("workspace_id")),
                "workspace_name": workspace_name,
            },
            "entities": entities,
            "files": files,
            "missing_files": missing,
            "encryption": {
                "sensitive_fields": {n: sorted(s.sensitive) for n, s in ENTITIES.items() if s.sensitive},
                "key_check": crypto.encrypt(KEY_CHECK),
            },
            "notice_en": NOTICE_EN,
            "notice_gu": NOTICE_GU,
        }
        manifest["signature"] = _sign(settings.secret_key, manifest)
        z.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True))
    return manifest


def export_summary(manifest: dict) -> dict:
    return {
        "entities": {k: v["count"] for k, v in manifest["entities"].items() if v["count"]},
        "files": len(manifest["files"]),
        "missing_files": len(manifest["missing_files"]),
        "schema_revision": manifest["schema_revision"],
    }


# ----------------------------------------------------------------- restore --
def workspace_is_empty(db) -> bool:
    for spec in ENTITIES.values():
        if db.scalars(select(spec.model.id).limit(1)).first() is not None:
            return False
    return True


def _read(z: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    if info.file_size > limit:
        raise RestoreRefused(f"{info.filename} is too large", code="export_too_large", status=413)
    with z.open(info) as fh:
        data = fh.read(limit + 1)
    if len(data) > limit:  # the header lied about the size
        raise RestoreRefused(f"{info.filename} is too large", code="export_too_large", status=413)
    return data


def _remap(value, ids: dict[str, str]):
    if isinstance(value, str):
        return ids.get(value, value)
    if isinstance(value, list):
        return [_remap(v, ids) for v in value]
    if isinstance(value, dict):
        return {ids.get(k, k): _remap(v, ids) for k, v in value.items()}
    return value


def _ts(value) -> dt.datetime | None:
    return dt.datetime.fromisoformat(value) if value else None


def restore_workspace(svc: RecordService, settings, source: IO[bytes], *, max_bytes: int) -> dict:
    """Validate the whole export first, then insert everything in one transaction (the
    caller commits). Returns counts; raises :class:`RestoreRefused` before writing
    anything when a check fails."""
    db = svc.s
    tenant_id = db.info["tenant_id"]
    workspace_id = uuid.UUID(str(db.info["workspace_id"]))
    if not workspace_is_empty(db):
        raise RestoreRefused(
            "Restore only into a new, empty workspace: this workspace already holds records",
            code="workspace_not_empty",
            status=409,
        )
    try:
        z = zipfile.ZipFile(source)
    except (zipfile.BadZipFile, ValueError) as exc:
        raise RestoreRefused("The file is not a workspace export (not a ZIP file)") from exc
    with z:
        infos = {i.filename: i for i in z.infolist()}
        if len(infos) > MAX_MEMBERS or sum(i.file_size for i in infos.values()) > max_bytes:
            raise RestoreRefused("The export is too large to restore here", code="export_too_large", status=413)
        if MANIFEST not in infos:
            raise RestoreRefused("The file has no manifest.json")
        try:
            manifest = json.loads(_read(z, infos[MANIFEST], MAX_MANIFEST_BYTES))
        except ValueError as exc:
            raise RestoreRefused("manifest.json is not valid JSON") from exc
        if manifest.get("format") != FORMAT or manifest.get("format_version") != FORMAT_VERSION:
            raise RestoreRefused("Unknown export format or version", code="unsupported_format")
        here_rev, there_rev = schema_revision(), manifest.get("schema_revision")
        if manifest.get("schema_fingerprint") != schema_fingerprint() or (
            "unknown" not in (here_rev, there_rev) and here_rev != there_rev
        ):
            raise RestoreRefused(
                f"The export was made with database schema {there_rev}; this server runs {here_rev}. "
                "Restore it on a server running the same version.",
                code="schema_mismatch",
                status=409,
                details={"export": there_rev, "server": here_rev},
            )
        try:
            ok_key = crypto.decrypt((manifest.get("encryption") or {}).get("key_check")) == KEY_CHECK
        except ValueError:
            ok_key = False
        if not ok_key:
            raise RestoreRefused(
                "This server's field-encryption key cannot read the export's Aadhaar/PAN/bank values",
                code="encryption_key_mismatch",
            )

        entities = manifest.get("entities") or {}
        files = manifest.get("files") or {}
        listed = {MANIFEST} | {e.get("path") for e in entities.values()} | {f.get("path") for f in files.values()}
        unexpected = sorted(set(infos) - listed)
        if unexpected:
            raise RestoreRefused(
                f"The export holds files the manifest does not list: {', '.join(unexpected[:5])}",
                code="unexpected_member",
            )

        # 1. read and verify every entity file
        records: dict[str, list[dict]] = {}
        for name, meta in entities.items():
            spec = ENTITIES.get(name)
            path = meta.get("path")
            if spec is None or path != f"entities/{name}.jsonl" or path not in infos:
                raise RestoreRefused(f"Unknown or missing entity file for '{name}'", code="schema_mismatch")
            data = _read(z, infos[path], max_bytes)
            if _sha(data) != meta.get("sha256"):
                raise RestoreRefused(f"{path} does not match its checksum", code="checksum_mismatch")
            try:
                rows = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
            except ValueError as exc:
                raise RestoreRefused(f"{path} is not valid JSON lines") from exc
            if len(rows) != meta.get("count"):
                raise RestoreRefused(f"{path} has {len(rows)} records, the manifest says {meta.get('count')}")
            allowed = set(spec.fields) | SYSTEM_FIELDS
            for r in rows:
                extra = set(r) - allowed
                if extra:
                    raise RestoreRefused(
                        f"{name} records carry unknown fields: {sorted(extra)}", code="schema_mismatch"
                    )
            records[name] = rows

        # 2. verify every blob
        blobs: dict[str, bytes] = {}
        for sha, meta in files.items():
            if not SHA256_RE.match(sha) or meta.get("path") != f"files/{sha}" or meta["path"] not in infos:
                raise RestoreRefused(f"Invalid file entry {sha[:16]}")
            data = _read(z, infos[meta["path"]], max_bytes)
            if _sha(data) != sha:
                raise RestoreRefused(f"files/{sha[:12]}… does not match its checksum", code="checksum_mismatch")
            blobs[sha] = data

    signed_here = hmac.compare_digest(str(manifest.get("signature", "")), _sign(settings.secret_key, manifest))

    # 3. new ids for this workspace; references are rewritten through the same map
    ids = {
        r["id"]: str(uuid.uuid5(workspace_id, r["id"]))
        for rows in records.values()
        for r in rows
        if isinstance(r.get("id"), str)
    }
    storage = get_storage(settings)
    counts: dict[str, int] = {}
    try:
        for name in table_order():
            rows = records.get(name) or []
            if not rows:
                continue
            spec = ENTITIES[name]
            prepared = []
            for r in rows:
                plain = reveal(spec, {k: r.get(k) for k in spec.fields if k in r}, include_sensitive=True)
                values = {
                    k: (v if k in spec.sensitive else _remap(v, ids)) for k, v in plain.items() if k in spec.fields
                }
                if name == "stored_file":
                    values["storage_key"] = blob_key(tenant_id, values["sha256"])
                    values["storage_driver"] = getattr(storage, "name", "local")
                prepared.append(
                    {
                        "id": uuid.UUID(ids[r["id"]]),
                        "version": int(r.get("version") or 1),
                        "created_at": _ts(r.get("created_at")),
                        "updated_at": _ts(r.get("updated_at")),
                        "updated_by": uuid.UUID(r["updated_by"]) if r.get("updated_by") else None,
                        "deleted_at": _ts(r.get("deleted_at")),
                        "fields": {k: from_json(spec, k, v) for k, v in values.items()},
                    }
                )
            svc.import_records(spec, prepared)
            counts[name] = len(prepared)
    except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
        raise RestoreRefused(f"The export holds an invalid record: {exc}") from exc

    stored = 0
    for sha, data in blobs.items():
        key = blob_key(tenant_id, sha)
        if not storage.exists(key):
            storage.put(key, data)
            stored += 1
    summary = {
        "records": counts,
        "files": len(blobs),
        "files_written": stored,
        "missing_files": len(manifest.get("missing_files") or []),
        "schema_revision": manifest.get("schema_revision"),
        "signed_by_this_server": signed_here,
        "source": manifest.get("source"),
        "exported_at": manifest.get("exported_at"),
    }
    svc.audit("data.restore", "workspace", workspace_id, {k: v for k, v in summary.items() if k != "source"})
    return summary
