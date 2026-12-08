"""DPDP data-principal requests: SLA dates, the access package, and erasure by
pseudonymisation that keeps what the law requires to be retained.

The rules (response days, which fields are personal, which records must be retained
and on what basis, which fields those records still need) are DATA in
``packs/dpdp_rules_sample.json`` - a DRAFT whose values are all marked VERIFY.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import io
import json
import zipfile
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select

from app.core.storage import get_storage
from app.models import DocumentRecord, RecordRevision, StoredFile, SyncConflict
from app.sync.registry import ENTITIES, protect, to_json
from app.sync.service import RecordService, ServiceError

PACK = Path(__file__).resolve().parent / "packs" / "dpdp_rules_sample.json"
SUBJECTS = ("employee", "student")
REQUEST_TYPES = ("access", "correction", "erasure")
SUBJECT_FK = {"employee": "employee_id", "student": "student_id"}
# Writes made by the erasure need these on top of data.requests.
ERASURE_PERMISSIONS = ("employee.sensitive.write", "employee.financial.write", "student.sensitive.write")

NOTICE_EN = (
    "Response times, personal fields and retention bases come from a DRAFT rule pack whose values are marked "
    "VERIFY. Confirm them with your legal adviser / Data Protection Officer against the DPDP Act, 2023, the "
    "notified DPDP Rules and the applicable service, pension, accounts and school-record rules. Erasure "
    "cannot be undone."
)
NOTICE_GU = (
    "જવાબનો સમય, વ્યક્તિગત ક્ષેત્રો અને જાળવણીના આધાર ડ્રાફ્ટ નિયમ-પેક પરથી છે, જેના મૂલ્યો 'ચકાસો' તરીકે "
    "ચિહ્નિત છે. DPDP અધિનિયમ, 2023, જાહેર થયેલા DPDP નિયમો અને લાગુ સેવા, પેન્શન, હિસાબ તથા શાળા-રેકર્ડ "
    "નિયમો સામે તમારા કાનૂની સલાહકાર / ડેટા પ્રોટેક્શન ઓફિસર પાસે ખાતરી કરો. ભૂંસી નાખેલી માહિતી પાછી મળતી નથી."
)


@lru_cache
def rules() -> dict:
    return json.loads(PACK.read_text(encoding="utf-8"))


def sla_due(request_type: str, received_on: dt.date) -> dt.date:
    return received_on + dt.timedelta(days=int(rules()["sla_days"][request_type]["days"]))


def linked_specs(subject: str) -> list[tuple[str, str]]:
    """(entity, fk column) of every registered entity that points at this kind of subject."""
    fk = SUBJECT_FK[subject]
    return [(name, fk) for name, spec in ENTITIES.items() if fk in spec.fields]


def linked_counts(svc: RecordService, subject: str, subject_id) -> dict[str, int]:
    """Live linked rows per entity (all of them, whatever the actor's school scope: the
    retention decision must see every record that has to be kept)."""
    out: dict[str, int] = {}
    for name, fk in linked_specs(subject):
        model = ENTITIES[name].model
        n = len(
            svc.s.scalars(select(model.id).where(getattr(model, fk) == subject_id, model.deleted_at.is_(None))).all()
        )
        if n:
            out[name] = n
    docs = len(
        svc.s.scalars(
            select(DocumentRecord.id).where(
                DocumentRecord.linked_entity == subject,
                DocumentRecord.linked_id == subject_id,
                DocumentRecord.deleted_at.is_(None),
            )
        ).all()
    )
    if docs:
        out["document_record"] = docs
    return out


def erasure_plan(svc: RecordService, subject: str, subject_obj) -> dict:
    """Which personal fields can be erased now, which are kept and why. Names only,
    never values."""
    cfg = rules()["subjects"][subject]
    counts = linked_counts(svc, subject, subject_obj.id)
    retained, kept = [], set()
    for rule in cfg["retention"]:
        n = 1 if rule.get("always") else counts.get(rule["entity"], 0)
        if not n:
            continue
        kept |= set(rule.get("keeps_fields") or [])
        retained.append(
            {
                "entity": rule["entity"],
                "records": n,
                "basis_en": rule["basis_en"],
                "basis_gu": rule.get("basis_gu"),
                "reference": rule.get("reference"),
                "keeps_fields": rule.get("keeps_fields") or [],
            }
        )
    erase = []
    for f, action in cfg["personal_fields"].items():
        value = getattr(subject_obj, f, None)
        if f in kept or value in (None, "", {}, []):
            continue
        erase.append({"field": f, "action": action})
    retained_entities = {r["entity"] for r in retained}
    review = [{"entity": e, "records": n} for e, n in sorted(counts.items()) if e not in retained_entities]
    return {
        "subject_entity": subject,
        "subject_id": str(subject_obj.id),
        "rules_version": rules()["version"],
        "erase": erase,
        "kept_fields": sorted(kept),
        "retained": retained,
        "review_manually": review,
    }


def refusal_text(plan: dict) -> str:
    bases = "; ".join(f"{r['basis_en']} ({r['reference']}) - {r['records']} record(s)" for r in plan["retained"])
    return "Nothing can be erased: the remaining personal data must be retained. Retention basis: " + (
        bases or "none recorded"
    )


def _pseudonym(secret: str, subject_id, prefix: str) -> str:
    token = hmac.new(secret.encode(), str(subject_id).encode(), hashlib.sha256).hexdigest()[:8].upper()
    return f"{prefix}-{token}"


def execute_erasure(svc: RecordService, secret: str, subject: str, subject_obj, fields: list[dict]) -> dict:
    """Pseudonymise/clear ``fields`` on the subject's master record (through RecordService,
    so the change is versioned, synced and audited), then scrub the old values of those
    fields from the record's revision history and sync-conflict copies."""
    cfg = rules()["subjects"][subject]
    pseudo = _pseudonym(secret, subject_obj.id, cfg.get("pseudonym_prefix", "ERASED"))
    spec = ENTITIES[subject]
    values = {}
    for item in fields:
        f = item["field"]
        if item["action"] == "pseudonym":
            values[f] = pseudo
        elif f == "custom":
            values[f] = {}
        else:
            values[f] = None
    svc.update(subject, subject_obj.id, values)
    scrub = protect(spec, {k: to_json(v) for k, v in values.items()})
    revisions = 0
    for rev in svc.s.scalars(
        select(RecordRevision).where(RecordRevision.entity == subject, RecordRevision.record_id == subject_obj.id)
    ):
        data = dict(rev.data or {})
        if set(data) & set(values):
            data.update({k: v for k, v in scrub.items() if k in data})
            rev.data = data
            revisions += 1
    for c in svc.s.scalars(
        select(SyncConflict).where(SyncConflict.entity == subject, SyncConflict.record_id == subject_obj.id)
    ):
        c.client_data = {**(c.client_data or {}), **{k: v for k, v in scrub.items() if k in (c.client_data or {})}}
        c.server_data = {**(c.server_data or {}), **{k: v for k, v in scrub.items() if k in (c.server_data or {})}}
    return {"erased_fields": sorted(values), "pseudonym": pseudo, "history_versions_scrubbed": revisions}


def access_package(svc: RecordService, settings, subject: str, subject_obj, request_view: dict) -> bytes:
    """ZIP of the person's records: the master record, every linked record the actor
    may read, documents linked to the person (metadata and files), and a README."""
    buf = io.BytesIO()
    storage = get_storage(settings)
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "person.json", json.dumps(svc.to_dict(subject, subject_obj), ensure_ascii=False, indent=1, default=str)
        )
        index = {}
        for name, fk in linked_specs(subject):
            try:
                stmt = svc.query(name)
            except ServiceError:  # no read permission for that module: not included
                continue
            model = ENTITIES[name].model
            rows = svc.s.scalars(stmt.where(getattr(model, fk) == subject_obj.id)).all()
            if rows:
                z.writestr(
                    f"records/{name}.json",
                    json.dumps([svc.to_dict(name, r) for r in rows], ensure_ascii=False, indent=1, default=str),
                )
                index[name] = len(rows)
        docs = []
        if svc.actor.can("file.read"):
            for d in svc.s.scalars(
                svc.query("document_record").where(
                    DocumentRecord.linked_entity == subject, DocumentRecord.linked_id == subject_obj.id
                )
            ):
                entry = svc.to_dict("document_record", d)
                f = svc.s.get(StoredFile, d.current_file_id) if d.current_file_id else None
                if f is not None and storage.exists(f.storage_key):
                    path = f"files/{f.sha256[:12]}-{f.original_name}"
                    z.writestr(path, storage.get(f.storage_key))
                    entry["file_in_package"] = path
                docs.append(entry)
        if docs:
            z.writestr("records/documents.json", json.dumps(docs, ensure_ascii=False, indent=1, default=str))
            index["document_record"] = len(docs)
        z.writestr(
            "README.txt",
            "\n".join(
                [
                    "Personal data held about this person (DPDP Act, 2023 - access request).",
                    "આ વ્યક્તિ વિશે રાખેલી વ્યક્તિગત માહિતી (DPDP અધિનિયમ, 2023 - માહિતી મેળવવાની વિનંતી).",
                    "",
                    f"Request: {request_view['id']}  received on {request_view['received_on']}",
                    f"Generated: {dt.datetime.now(dt.UTC).isoformat()}",
                    "Records: " + json.dumps(index, ensure_ascii=False),
                    "",
                    NOTICE_EN,
                    NOTICE_GU,
                ]
            ),
        )
    return buf.getvalue()
