"""Document management: uploads, versions, previews, validation, tenancy, retention, attachments."""

import hashlib
import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.storage import LocalStorage, S3Storage, check_key
from app.files.validation import DOCX, check_upload, content_disposition, sanitize_filename, sniff_mime
from app.main import create_app

from .conftest import login_member, make_settings, register
from .test_sync import change, push

F = "/api/v1/files"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + bytes(range(64))
EXE = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff" + b"\x00" * 200 + b"This program cannot be run in DOS mode"


def _docx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document/>")
    return buf.getvalue()


def upload(acc, data, name="order.pdf", **form):
    return acc.post(f"{F}/documents", files={"file": (name, data, "application/octet-stream")}, data=form)


def _emp(owner, **kw):
    r = owner.post("/api/v1/data/employees", json={"fields": {"name_en": "Asha", "name_gu": "આશા", **kw}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ------------------------------------------------------------- unit checks
def test_sniffing_and_sanitising():
    assert sniff_mime(PDF) == "application/pdf"
    assert sniff_mime(PNG) == "image/png"
    assert sniff_mime(b"\xff\xd8\xff\xe0JFIF") == "image/jpeg"
    assert sniff_mime(_docx()) == DOCX
    assert sniff_mime(EXE, "salary.pdf") == "application/x-msdownload"
    assert sniff_mime(b"\x7fELF\x02\x01") == "application/x-executable"
    assert sniff_mime(b"<svg onload=alert(1)>", "x.txt") == "text/html"
    assert sniff_mime("નામ,પગાર\nઆશા,100\n".encode(), "list.csv") == "text/csv"

    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("..\\..\\windows\\system32\\cmd.exe") == "cmd.exe"
    assert sanitize_filename("..") == "file"
    assert sanitize_filename("/") == "file"
    assert sanitize_filename(".htaccess") == "htaccess"
    assert sanitize_filename("a\x00b\r\n<script>.pdf") == "a_b___script_.pdf"
    assert sanitize_filename("CON.txt") == "_CON.txt"
    assert sanitize_filename("સેવાપોથી નોંધ.pdf") == "સેવાપોથી નોંધ.pdf"
    assert len(sanitize_filename("x" * 500 + ".pdf")) <= 150

    allowed = ["application/pdf", "image/png"]
    # wrong extension is corrected to the real type; executables are refused whatever the name
    assert check_upload(PNG, "photo.pdf", max_bytes=10_000, allowed=allowed) == ("image/png", "photo.png")
    with pytest.raises(ValueError):
        check_upload(EXE, "salary.pdf", max_bytes=10_000, allowed=allowed)
    with pytest.raises(ValueError):
        check_upload(PDF, "a.pdf", max_bytes=10, allowed=allowed)
    for bad in ("../x", "a/../b", "/abs", "a//b", ".hidden"):
        with pytest.raises(ValueError):
            check_key(bad)
    h = content_disposition("inline", "સેવા.pdf")
    assert h.startswith('inline; filename="') and "filename*=UTF-8''%E0%AA" in h


class FakeS3:
    """In-memory stand-in for a boto3 S3 client (no network)."""

    def __init__(self):
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_object(self, Bucket, Key, Body, Metadata=None):
        self.objects[(Bucket, Key)] = bytes(Body)

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def head_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            err = Exception("Not Found")
            err.response = {"Error": {"Code": "404"}}
            raise err
        return {}


def test_s3_driver_with_fake_client(tmp_path, monkeypatch):
    fake = FakeS3()
    s3 = S3Storage("scp-files", prefix="/prod/", client=fake)
    digest = s3.put("t/w/a.pdf", PDF)
    assert digest == hashlib.sha256(PDF).hexdigest()
    assert ("scp-files", "prod/t/w/a.pdf") in fake.objects
    assert s3.exists("t/w/a.pdf") and not s3.exists("t/w/missing.pdf")
    assert s3.get("t/w/a.pdf") == PDF
    with pytest.raises(ValueError):
        s3.put("../escape", b"x")

    # the API stores and serves through whichever driver is configured
    import app.api.files as files_api

    monkeypatch.setattr(files_api, "get_storage", lambda settings: s3)
    app = create_app(make_settings(tmp_path, name="s3"))
    with TestClient(app) as c:
        owner = register(c)
        doc = upload(owner, PDF).json()["document"]
        assert any(k[1].startswith(f"prod/{owner.tenant_id}/blobs/") for k in fake.objects)
        assert owner.get(f"{F}/documents/{doc['id']}/download").content == PDF
    assert not (tmp_path / "s3-files").exists() or not any((tmp_path / "s3-files").rglob("*.pdf"))


# --------------------------------------------------------------------- API
def test_upload_download_roundtrip_and_dedupe(owner, app):
    r = upload(owner, PDF, name="નિમણૂક હુકમ.pdf", category="appointment_order", tags="order, 2024 ,order")
    assert r.status_code == 201, r.text
    doc = r.json()["document"]
    assert doc["title"] == "નિમણૂક હુકમ.pdf" and doc["tags"] == ["order", "2024"]
    assert doc["file"]["sha256"] == hashlib.sha256(PDF).hexdigest() and doc["file"]["size_bytes"] == len(PDF)
    assert doc["file"]["mime_type"] == "application/pdf" and r.json()["duplicates"] == []

    d = owner.get(f"{F}/documents/{doc['id']}/download")
    assert d.status_code == 200 and d.content == PDF
    assert d.headers["content-type"] == "application/pdf"
    assert d.headers["content-disposition"].startswith("attachment;")
    assert "filename*=UTF-8''" in d.headers["content-disposition"]

    # same bytes again: one stored file, flagged as a duplicate
    r2 = upload(owner, PDF, name="copy.pdf").json()
    assert r2["document"]["file"]["id"] == doc["file"]["id"]
    assert r2["duplicates"] == [{"id": doc["id"], "title": doc["title"]}]
    root = Path(app.state.settings.storage_dir)
    assert len([p for p in root.rglob("*") if p.is_file()]) == 1

    listed = owner.get(f"{F}/documents", params={"category": "appointment_order"}).json()
    assert [x["id"] for x in listed] == [doc["id"]]
    assert [x["id"] for x in owner.get(f"{F}/documents", params={"tag": "2024"}).json()] == [doc["id"]]
    audit = owner.get("/api/v1/audit", params={"entity": "document_record"}).json()
    assert {"file.upload", "file.download"} <= {a["action"] for a in audit}


def test_versioning_keeps_old_versions_and_previews(owner):
    doc = upload(owner, PNG, name="scan.png", title="Charge report").json()["document"]
    r = owner.post(
        f"{F}/documents/{doc['id']}/versions",
        files={"file": ("charge-report-signed.pdf", PDF, "application/pdf")},
        data={"note": "Signed copy"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["document"]["current_version"] == 2
    detail = owner.get(f"{F}/documents/{doc['id']}").json()
    assert [v["version_no"] for v in detail["versions"]] == [2, 1]
    assert detail["versions"][0]["note"] == "Signed copy"
    assert detail["versions"][1]["file"]["mime_type"] == "image/png"

    assert owner.get(f"{F}/documents/{doc['id']}/download").content == PDF
    old = owner.get(f"{F}/documents/{doc['id']}/download", params={"version": 1})
    assert old.content == PNG and old.headers["content-type"] == "image/png"
    assert owner.get(f"{F}/documents/{doc['id']}/download", params={"version": 9}).status_code == 404

    p = owner.get(f"{F}/documents/{doc['id']}/preview")
    assert p.headers["content-type"] == "application/pdf"
    assert p.headers["content-disposition"].startswith('inline; filename="charge-report-signed.pdf"')
    img = owner.get(f"{F}/documents/{doc['id']}/preview", params={"version": 1})
    assert img.headers["content-type"] == "image/png" and img.headers["content-disposition"].startswith("inline;")

    w = upload(owner, _docx(), name="letter.docx").json()["document"]
    wp = owner.get(f"{F}/documents/{w['id']}/preview")
    assert wp.headers["content-type"] == DOCX and wp.headers["content-disposition"].startswith("attachment;")


def test_disguised_executable_and_html_are_rejected(owner):
    r = upload(owner, EXE, name="salary-slip.pdf")
    assert r.status_code == 415 and r.json()["error"]["code"] == "file_type_not_allowed"
    assert upload(owner, b"<html><script>alert(1)</script>", name="note.txt").status_code == 415
    assert upload(owner, b"", name="empty.pdf").status_code == 422
    assert owner.get(f"{F}/documents").json() == []


def test_size_limit_from_settings(tmp_path):
    app = create_app(make_settings(tmp_path, name="small", file_max_bytes=1024))
    with TestClient(app) as c:
        owner = register(c)
        assert upload(owner, PDF).status_code == 201
        big = PDF + b"0" * 2000
        r = upload(owner, big)
        assert r.status_code == 413 and r.json()["error"]["code"] == "file_too_large"
        assert owner.get(f"{F}/config").json()["max_bytes"] == 1024


def test_path_traversal_names_are_neutralised(owner, app):
    r = upload(owner, PDF, name="../../../etc/passwd.pdf")
    assert r.status_code == 201, r.text
    doc = r.json()["document"]
    assert doc["file"]["original_name"] == "passwd.pdf" and doc["title"] == "passwd.pdf"
    r = upload(owner, PNG, name="..\\..\\boot.ini")
    assert r.json()["document"]["file"]["original_name"] == "boot.png"  # real type wins over the name
    root = Path(app.state.settings.storage_dir).resolve()
    for p in root.rglob("*"):
        assert root in p.resolve().parents
        assert "passwd" not in p.name and "boot" not in p.name  # keys are content hashes, not names
    assert not (root.parent / "etc").exists()
    d = owner.get(f"{F}/documents/{doc['id']}/download")
    assert d.headers["content-disposition"].startswith('attachment; filename="passwd.pdf"')


def test_cross_tenant_access_is_404(client, owner):
    emp = _emp(owner)
    doc = upload(owner, PDF, linked_entity="employee", linked_id=emp).json()["document"]
    other = register(client, org="Another School")
    for path in ("", "/download", "/preview"):
        assert other.get(f"{F}/documents/{doc['id']}{path}").status_code == 404
    r = other.post(f"{F}/documents/{doc['id']}/versions", files={"file": ("x.pdf", PDF + b"1", "application/pdf")})
    assert r.status_code == 404
    assert other.post(f"{F}/documents/{doc['id']}/delete", json={"reason": "not mine at all"}).status_code == 404
    assert other.get(f"{F}/documents").json() == []
    # linking to another tenant's employee is refused too
    assert upload(other, PNG, linked_entity="employee", linked_id=emp).status_code == 404
    # same bytes in another tenant: stored separately (dedupe is per tenant)
    mine = upload(other, PDF).json()["document"]
    assert mine["file"]["id"] != doc["file"]["id"]


def test_permissions(client, owner):
    doc = upload(owner, PDF).json()["document"]
    viewer = login_member(client, owner, "viewer")
    assert viewer.get(f"{F}/documents/{doc['id']}/download").status_code == 200
    assert upload(viewer, PNG).status_code == 403
    teacher = login_member(client, owner, "teacher")  # no file.read
    assert teacher.get(f"{F}/documents/{doc['id']}/download").status_code == 403
    assert teacher.get(f"{F}/documents").status_code == 403
    entry = login_member(client, owner, "data_entry")  # file.write but not file.delete
    assert entry.post(f"{F}/documents/{doc['id']}/delete", json={"reason": "wrong upload"}).status_code == 403
    [res] = push(entry, change("document_record", doc["id"], doc["version"], {}, op="delete"))
    assert res["status"] == "rejected" and "file.delete" in res["error"]["message"]
    assert owner.get(f"{F}/documents/{doc['id']}").status_code == 200


def test_soft_delete_is_audited_and_keeps_versions(client, owner, app):
    doc = upload(owner, PDF, title="Old circular").json()["document"]
    assert owner.post(f"{F}/documents/{doc['id']}/delete", json={"reason": "x"}).status_code == 422
    r = owner.post(f"{F}/documents/{doc['id']}/delete", json={"reason": "Uploaded to the wrong employee"})
    assert r.status_code == 200, r.text
    assert owner.get(f"{F}/documents/{doc['id']}").status_code == 404
    assert owner.get(f"{F}/documents/{doc['id']}/download").status_code == 404
    assert owner.get(f"{F}/documents").json() == []
    [gone] = owner.get(f"{F}/documents", params={"include_deleted": True}).json()
    assert gone["deleted_at"] and gone["deletion_reason"] == "Uploaded to the wrong employee"
    viewer = login_member(client, owner, "viewer")
    assert viewer.get(f"{F}/documents", params={"include_deleted": True}).status_code == 403
    audit = owner.get("/api/v1/audit", params={"entity": "document_record", "record_id": doc["id"]}).json()
    [ev] = [a for a in audit if a["action"] == "file.soft_delete"]
    assert ev["details"]["reason"] == "Uploaded to the wrong employee" and ev["actor_id"] == owner.user_id
    # the bytes are never removed
    root = Path(app.state.settings.storage_dir)
    assert [p.read_bytes() for p in root.rglob("*") if p.is_file()] == [PDF]


def test_retention_policies_and_report(client, owner):
    clerk = login_member(client, owner, "clerk")
    assert clerk.post(f"{F}/retention/policies/import-sample").status_code == 403
    drafts = owner.post(f"{F}/retention/policies/import-sample").json()
    assert {p["category"] for p in drafts} >= {"service_book", "leave_application"}
    assert all(p["status"] == "draft" and "VERIFY" in (p["reference"] or "") for p in drafts)
    assert owner.post(f"{F}/retention/policies/import-sample").json() == []  # no duplicates

    upload(owner, PDF, category="leave_application", document_date="2015-04-01", title="CL application")
    upload(owner, PNG, category="service_book", document_date="1990-01-01", title="Old service page")
    upload(owner, _docx(), category="minutes", document_date="2001-01-01", title="Meeting")
    recent = upload(owner, PDF + b"2", category="leave_application", document_date="2025-06-01").json()

    # drafts are not used: nothing is past retention yet
    rep = owner.get(f"{F}/retention/report", params={"as_of": "2026-01-01"}).json()
    assert rep["past_retention"] == [] and rep["notice_gu"] and rep["notice_en"]

    by_cat = {p["category"]: p for p in drafts}
    leave_pol = by_cat["leave_application"]
    r = owner.post(f"{F}/retention/policies/{leave_pol['id']}/approve", json={"note": "Checked with rules"})
    assert r.status_code == 200, r.text
    assert owner.patch(f"{F}/retention/policies/{leave_pol['id']}", json={"keep_years": 1}).status_code == 403
    owner.post(f"{F}/retention/policies/{by_cat['service_book']['id']}/approve", json={"note": "Permanent"})

    rep = owner.get(f"{F}/retention/report", params={"as_of": "2026-01-01"}).json()
    [row] = rep["past_retention"]
    assert row["title"] == "CL application" and row["retain_until"] == "2018-04-01" and row["keep_years"] == 3
    assert rep["kept_forever"] == 1
    assert rep["categories_without_policy"] == [{"category": "minutes", "documents": 1}]
    assert recent["document"]["id"] not in {r["id"] for r in rep["past_retention"]}
    # the report never deletes anything
    assert len(owner.get(f"{F}/documents").json()) == 4

    # a new approved policy retires the old one for the category
    new = owner.post(
        f"{F}/retention/policies", json={"category": "leave_application", "label_en": "Leave", "keep_years": 20}
    ).json()
    owner.post(f"{F}/retention/policies/{new['id']}/approve", json={"note": "Revised schedule"})
    statuses = {p["id"]: p["status"] for p in owner.get(f"{F}/retention/policies").json()}
    assert statuses[leave_pol["id"]] == "retired" and statuses[new["id"]] == "approved"
    assert owner.get(f"{F}/retention/report", params={"as_of": "2026-01-01"}).json()["past_retention"] == []


def test_retention_maker_checker(client, owner):
    admin = login_member(client, owner, "admin")
    p = admin.post(f"{F}/retention/policies", json={"category": "other", "label_en": "Other", "keep_years": 5}).json()
    r = admin.post(f"{F}/retention/policies/{p['id']}/approve", json={"note": "self approval"})
    assert r.status_code == 403
    assert owner.post(f"{F}/retention/policies/{p['id']}/approve", json={"note": "second person"}).status_code == 200


def test_service_event_attachments(client, owner):
    emp = _emp(owner)
    ev = owner.post(
        "/api/v1/data/service-events",
        json={"fields": {"employee_id": emp, "event_type": "increment", "effective_date": "2024-07-01"}},
    ).json()
    r = owner.post(
        f"{F}/service-events/{ev['id']}/attachments",
        files={"file": ("increment-order.pdf", PDF, "application/pdf")},
    )
    assert r.status_code == 201, r.text
    doc = r.json()["document"]
    assert doc["linked_entity"] == "service_event" and doc["linked_id"] == ev["id"]
    assert doc["category"] == "service_book" and doc["document_date"] == "2024-07-01"
    event = owner.get(f"/api/v1/data/service-events/{ev['id']}").json()
    assert event["attachment_file_ids"] == [doc["id"]]
    [listed] = owner.get(f"{F}/service-events/{ev['id']}/attachments").json()
    assert listed["id"] == doc["id"] and listed["file"]["inline"] is True
    assert [d["id"] for d in owner.get(f"{F}/documents", params={"linked_id": ev["id"]}).json()] == [doc["id"]]

    viewer = login_member(client, owner, "viewer")
    assert len(viewer.get(f"{F}/service-events/{ev['id']}/attachments").json()) == 1
    r = viewer.post(f"{F}/service-events/{ev['id']}/attachments", files={"file": ("a.pdf", PDF, "application/pdf")})
    assert r.status_code == 403
    other = register(client, org="Elsewhere")
    assert other.get(f"{F}/service-events/{ev['id']}/attachments").status_code == 404


def test_local_storage_keeps_keys_inside_root(tmp_path):
    s = LocalStorage(str(tmp_path / "root"))
    s.put("t/blobs/ab/abc", b"x")
    assert s.exists("t/blobs/ab/abc") and s.get("t/blobs/ab/abc") == b"x"
    with pytest.raises(ValueError):
        s.get("../outside")
