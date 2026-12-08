"""Data portability: file content sync for desktop nodes, workspace export/restore,
sync status conflict counts."""

import copy
import hashlib
import io
import json
import os
import uuid
import zipfile

import pytest

from app.core.db import Base, make_engine, make_sessionmaker, scoped_session
from app.core.permissions import ALL
from app.core.storage import LocalStorage
from app.files.blobs import blob_key
from app.sync.client import HttpTransport, SyncClient
from app.sync.registry import ENTITIES, reveal
from app.sync.service import Actor, RecordService

from .conftest import Account, login_member, register
from .test_sync import change, push

F = "/api/v1/files"
D = "/api/v1/data"
P = "/api/v1/portability"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
EXE = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff" + b"\x00" * 200


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def upload(acc, data, name="order.pdf", **form):
    r = acc.post(f"{F}/documents", files={"file": (name, data, "application/octet-stream")}, data=form)
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------------------ desktop node --
@pytest.fixture
def node(tmp_path, owner, client):
    engine = make_engine(f"sqlite:///{tmp_path}/node.db")
    Base.metadata.create_all(engine)
    factory = make_sessionmaker(engine)
    tid, wid = uuid.UUID(owner.tenant_id), uuid.UUID(owner.workspace_id)
    transport = HttpTransport("http://testserver", owner.token, owner.workspace_id, "laptop-1", client=client)
    storage = LocalStorage(str(tmp_path / "node-files"))

    class Node:
        def __init__(self):
            self.storage = storage
            self.tenant_id = tid

        def session(self):
            return scoped_session(factory, tenant_id=tid, workspace_id=wid)

        def records(self, s):
            return RecordService(s, Actor(uuid.UUID(owner.user_id), ALL), mode="local")

        def client(self, file_content="eager"):
            return SyncClient(factory, tid, wid, transport, storage=storage, file_content=file_content)

        def add_document(self, data: bytes, title="Offline order"):
            """What the local API does on upload: bytes into storage, then the rows."""
            digest = sha(data)
            key = blob_key(tid, digest)
            storage.put(key, data)
            with self.session() as s:
                svc = self.records(s)
                f = svc.create(
                    "stored_file",
                    {
                        "sha256": digest,
                        "size_bytes": len(data),
                        "mime_type": "application/pdf",
                        "original_name": "order.pdf",
                        "storage_key": key,
                        "storage_driver": "local",
                    },
                )
                doc = svc.create(
                    "document_record",
                    {"title": title, "category": "other", "current_version": 1, "current_file_id": str(f.id)},
                )
                svc.create(
                    "document_version",
                    {"document_id": str(doc.id), "version_no": 1, "file_id": str(f.id), "original_name": "order.pdf"},
                )
                return doc.id, f.id

    return Node()


def test_node_uploads_file_content_before_pushing_metadata(node, owner, app):
    data = PDF + b"% offline scan\n"
    doc_id, _ = node.add_document(data)
    report = node.client().sync()
    assert report.ok and report.files_uploaded == 1 and report.pushed == 3, report
    r = owner.get(f"{F}/documents/{doc_id}/download")
    assert r.status_code == 200 and r.content == data
    server = LocalStorage(app.state.settings.storage_dir)
    assert server.get(blob_key(owner.tenant_id, sha(data))) == data
    # a second sync uploads nothing again
    again = node.client().sync()
    assert again.ok and again.files_uploaded == 0
    audit = owner.get("/api/v1/audit", params={"entity": "stored_file"}).json()
    assert [a["action"] for a in audit].count("file.blob_upload") == 1


def test_missing_local_bytes_are_never_pushed(node, owner):
    data = PDF + b"% lost\n"
    _, file_id = node.add_document(data)
    os.remove(node.storage._path(blob_key(node.tenant_id, sha(data))))
    report = node.client().sync()
    # the file row and the document/version that use it stay on this computer, visibly rejected
    assert report.ok and report.rejected == 3 and report.pushed == 0 and report.files_uploaded == 0, report
    assert node.client().status()["rejected"] == 3
    # the server never received the row
    page = owner.get("/api/v1/sync/pull", params={"since": 0}).json()
    assert str(file_id) not in {c["id"] for c in page["changes"]}


def test_node_downloads_pulled_files_eagerly_or_lazily(node, owner):
    data = PDF + b"% server upload\n"
    up = upload(owner, data)
    fid = up["document"]["file"]["id"]
    key = blob_key(node.tenant_id, sha(data))

    lazy = node.client(file_content="lazy").sync()
    assert lazy.ok and lazy.files_downloaded == 0 and not node.storage.exists(key)
    assert node.client(file_content="lazy").status()["files_missing"] == 1
    assert node.client(file_content="lazy").fetch_file(fid) == data  # on first use
    assert node.storage.exists(key)

    data2 = PDF + b"% second\n"
    upload(owner, data2)
    eager = node.client().sync()
    assert eager.ok and eager.files_downloaded == 1
    assert node.storage.get(blob_key(node.tenant_id, sha(data2))) == data2
    assert node.client().status()["files_missing"] == 0


def test_blob_endpoints_verify_hash_type_and_tenant(client, owner, app):
    data = PDF + b"% direct\n"
    h = {"Content-Type": "application/octet-stream"}
    r = owner.client.put(f"{F}/blobs/{sha(b'other')}", content=data, headers={**owner.headers, **h})
    assert r.status_code == 422 and r.json()["error"]["code"] == "checksum_mismatch"
    r = owner.client.put(f"{F}/blobs/{sha(EXE)}", content=EXE, headers={**owner.headers, **h})
    assert r.status_code == 415
    r = owner.client.put(f"{F}/blobs/not-a-hash", content=data, headers={**owner.headers, **h})
    assert r.status_code == 422
    first = owner.client.put(f"{F}/blobs/{sha(data)}", content=data, headers={**owner.headers, **h})
    second = owner.client.put(f"{F}/blobs/{sha(data)}", content=data, headers={**owner.headers, **h})
    assert first.json()["created"] is True and second.json()["created"] is False  # idempotent
    assert owner.post(f"{F}/blobs/missing", json={"sha256": [sha(data), sha(b"x")]}).json() == {"missing": [sha(b"x")]}
    big = PDF + b"0" * (app.state.settings.file_max_bytes + 1)
    assert owner.client.put(f"{F}/blobs/{sha(big)}", content=big, headers={**owner.headers, **h}).status_code == 413

    up = upload(owner, PDF + b"% read\n")
    s = up["document"]["file"]["sha256"]
    r = owner.get(f"{F}/blobs/{s}")
    assert r.status_code == 200 and sha(r.content) == s and r.headers["x-content-sha256"] == s
    # bytes uploaded without a stored_file row of this workspace cannot be read back
    assert owner.get(f"{F}/blobs/{sha(data)}").status_code == 404
    other = register(client)
    assert other.get(f"{F}/blobs/{s}").status_code == 404  # another tenant: not found
    viewer = login_member(client, owner, "viewer")
    r = viewer.client.put(f"{F}/blobs/{sha(data)}", content=data, headers={**viewer.headers, **h})
    assert r.status_code == 403


def test_stored_file_rows_cannot_point_at_another_tenants_blob(client, owner):
    other = register(client)
    data = PDF + b"% secret of another tenant\n"
    up = upload(other, data)
    digest = up["document"]["file"]["sha256"]
    fields = {
        "sha256": digest,
        "size_bytes": len(data),
        "mime_type": "application/pdf",
        "original_name": "x.pdf",
        "storage_key": blob_key(other.tenant_id, digest),
    }
    [res] = push(owner, change("stored_file", uuid.uuid4(), 0, fields))
    assert res["status"] == "rejected" and res["error"]["code"] == "invalid_value"


def test_sync_status_counts_only_visible_conflicts(client, owner):
    s1 = owner.post(f"{D}/schools", json={"fields": {"name_en": "A"}}).json()["id"]
    s2 = owner.post(f"{D}/schools", json={"fields": {"name_en": "B"}}).json()["id"]
    emp = owner.post(f"{D}/employees", json={"fields": {"name_en": "In A", "school_id": s1, "mobile": "1"}}).json()
    owner.patch(f"{D}/employees/{emp['id']}", json={"fields": {"mobile": "2"}})
    [res] = push(owner, change("employee", emp["id"], 1, {"mobile": "3"}))
    assert res["status"] == "conflict"
    clerk_b = login_member(client, owner, "clerk", school_ids=[s2])
    clerk_a = login_member(client, owner, "clerk", school_ids=[s1])
    assert owner.get("/api/v1/sync/status").json()["open_conflicts"] == 1
    assert clerk_a.get("/api/v1/sync/status").json()["open_conflicts"] == 1
    assert clerk_b.get("/api/v1/sync/status").json()["open_conflicts"] == 0
    assert clerk_b.get("/api/v1/sync/conflicts").json() == []


# ----------------------------------------------------------- export/restore --
def _seed(owner):
    school = owner.post(f"{D}/schools", json={"fields": {"name_en": "Shala", "name_gu": "શાળા"}}).json()
    emp = owner.post(
        f"{D}/employees",
        json={
            "fields": {
                "name_en": "Asha Patel",
                "name_gu": "આશા પટેલ",
                "school_id": school["id"],
                "aadhaar": "999988887777",
                "basic_pay": "45600.50",
                "date_of_birth": "1970-05-31",
            }
        },
    ).json()
    doc = upload(owner, PDF + b"% appointment\n", linked_entity="employee", linked_id=emp["id"])
    ev = owner.post(
        f"{D}/service-events",
        json={
            "fields": {
                "employee_id": emp["id"],
                "event_type": "appointment",
                "effective_date": "1995-06-15",
                "attachment_file_ids": [doc["document"]["id"]],
                "details": {"school_id": school["id"], "note": "first"},
            }
        },
    ).json()
    gone = owner.post(f"{D}/employees", json={"fields": {"name_en": "Removed"}}).json()
    owner.delete(f"{D}/employees/{gone['id']}")
    return {"school": school, "employee": emp, "doc": doc, "event": ev}


def _export(acc) -> bytes:
    r = acc.get(f"{P}/export")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip"
    return r.content


def _new_workspace(client, owner, name="Restored") -> Account:
    r = owner.post(f"{P}/workspaces", json={"name": name})
    assert r.status_code == 201, r.text
    acc = copy.copy(owner)
    acc.workspace_id = r.json()["workspace_id"]
    return acc


def _restore(acc, data: bytes):
    return acc.post(f"{P}/restore", files={"file": ("export.zip", data, "application/zip")})


def _records(zip_bytes: bytes) -> dict[str, list[dict]]:
    out = {}
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        manifest = json.loads(z.read("manifest.json"))
        for name, meta in manifest["entities"].items():
            spec = ENTITIES[name]
            rows = [json.loads(x) for x in z.read(meta["path"]).decode().splitlines() if x]
            out[name] = [reveal(spec, r, include_sensitive=True) for r in rows]
    return out


def _rewrite(zip_bytes: bytes, change_member) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as src, zipfile.ZipFile(buf, "w") as dst:
        for info in src.infolist():
            data = change_member(info.filename, src.read(info))
            if data is not None:
                dst.writestr(info.filename, data)
    return buf.getvalue()


def test_export_restore_roundtrip_gives_identical_records(client, owner):
    seed = _seed(owner)
    exported = _export(owner)
    with zipfile.ZipFile(io.BytesIO(exported)) as z:
        manifest = json.loads(z.read("manifest.json"))
        assert manifest["schema_revision"] and manifest["entities"]["employee"]["count"] == 2
        emp_line = z.read("entities/employee.jsonl").decode()
        assert "999988887777" not in emp_line  # Aadhaar stays encrypted in the file
        assert len(manifest["files"]) == 1

    target = _new_workspace(client, owner)
    assert target.get(f"{P}/status").json()["empty"] is True
    r = _restore(target, exported)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["records"]["employee"] == 2 and out["files"] == 1 and out["signed_by_this_server"] is True

    # every record is identical once ids are mapped into the new workspace
    wid = uuid.UUID(target.workspace_id)
    ids = {}
    before = _records(exported)
    for rows in before.values():
        for row in rows:
            ids[row["id"]] = str(uuid.uuid5(wid, row["id"]))

    def remap(v):
        if isinstance(v, str):
            return ids.get(v, v)
        if isinstance(v, list):
            return [remap(x) for x in v]
        if isinstance(v, dict):
            return {ids.get(k, k): remap(x) for k, x in v.items()}
        return v

    after = _records(_export(target))
    for name, rows in before.items():
        expected = sorted((remap(r) for r in rows), key=lambda r: r["id"])
        assert sorted(after[name], key=lambda r: r["id"]) == expected, name

    # the API reads them back: decrypted Aadhaar, exact Decimal pay, files, tombstones
    emp_id = ids[seed["employee"]["id"]]
    emp = target.get(f"{D}/employees/{emp_id}").json()
    assert (
        emp["aadhaar"] == "999988887777" and emp["basic_pay"] == "45600.50" and emp["school_id"] != seed["school"]["id"]
    )
    assert target.get(f"{D}/employees").json()["total"] == 1  # the deleted one stays deleted
    ev = target.get(f"{D}/service-events/{ids[seed['event']['id']]}").json()
    assert ev["attachment_file_ids"] == [ids[seed["doc"]["document"]["id"]]]
    assert ev["details"]["school_id"] == ids[seed["school"]["id"]]
    dl = target.get(f"{F}/documents/{ids[seed['doc']['document']['id']]}/download")
    assert dl.status_code == 200 and dl.content == PDF + b"% appointment\n"
    # devices of the new workspace pull the restored rows
    assert len(target.get("/api/v1/sync/pull", params={"since": 0}).json()["changes"]) >= 5
    audit = [a["action"] for a in target.get("/api/v1/audit").json()]
    assert "data.restore" in audit and "data.export" in audit
    assert "data.export" in [a["action"] for a in owner.get("/api/v1/audit").json()]


def test_restore_refuses_tampered_or_foreign_exports(client, owner):
    _seed(owner)
    exported = _export(owner)
    target = _new_workspace(client, owner)

    def bump_pay(name, data):
        return data.replace(b"Asha Patel", b"Asha Patil") if name == "entities/employee.jsonl" else data

    r = _restore(target, _rewrite(exported, bump_pay))
    assert r.status_code == 422 and r.json()["error"]["code"] == "checksum_mismatch"

    def swap_file(name, data):
        return b"%PDF-1.4 forged" if name.startswith("files/") else data

    r = _restore(target, _rewrite(exported, swap_file))
    assert r.status_code == 422 and r.json()["error"]["code"] == "checksum_mismatch"

    def extra(name, data):
        return data

    with_extra = _rewrite(exported, extra)
    buf = io.BytesIO(with_extra)
    with zipfile.ZipFile(buf, "a") as z:
        z.writestr("entities/evil.jsonl", b"{}")
    r = _restore(target, buf.getvalue())
    assert r.status_code == 422 and r.json()["error"]["code"] == "unexpected_member"

    def old_schema(name, data):
        if name != "manifest.json":
            return data
        m = json.loads(data)
        m["schema_revision"] = "0000aaaa"
        return json.dumps(m).encode()

    r = _restore(target, _rewrite(exported, old_schema))
    assert r.status_code == 409 and r.json()["error"]["code"] == "schema_mismatch"

    def other_key(name, data):
        if name != "manifest.json":
            return data
        m = json.loads(data)
        from cryptography.fernet import Fernet

        m["encryption"]["key_check"] = Fernet(Fernet.generate_key()).encrypt(b"scp-export-key-check").decode()
        return json.dumps(m).encode()

    r = _restore(target, _rewrite(exported, other_key))
    assert r.status_code == 422 and r.json()["error"]["code"] == "encryption_key_mismatch"
    assert _restore(target, b"not a zip").status_code == 422
    # nothing was written by the refused attempts
    assert target.get(f"{P}/status").json()["empty"] is True


def test_restore_refuses_a_workspace_that_holds_data(client, owner):
    _seed(owner)
    exported = _export(owner)
    r = _restore(owner, exported)
    assert r.status_code == 409 and r.json()["error"]["code"] == "workspace_not_empty"
    target = _new_workspace(client, owner)
    target.post(f"{D}/schools", json={"fields": {"name_en": "Already here"}})
    r = _restore(target, exported)
    assert r.status_code == 409 and r.json()["error"]["code"] == "workspace_not_empty"


def test_only_the_owner_exports_or_restores(client, owner):
    _seed(owner)
    other = register(client)
    r = client.get(f"{P}/export", headers={**other.headers, "X-Workspace-Id": owner.workspace_id})
    assert r.status_code == 403  # another tenant: no access to this workspace
    for role in ("admin", "headmaster", "clerk"):
        member = login_member(client, owner, role)
        assert member.get(f"{P}/export").status_code == 403
        assert member.post(f"{P}/workspaces", json={"name": "Mine"}).status_code == 403
    # other tenant's own export never contains this tenant's records
    other_zip = _export(other)
    assert b"Asha Patel" not in other_zip
