"""School administration: students, GR register, certificates, attendance, inward/outward."""

import datetime as dt
import io

import pytest
from openpyxl import load_workbook

from app.documents.pdf_renderer import chromium_path
from app.school_admin.certificates import academic_year_for, gr_sort_key
from app.school_admin.words import date_in_words, gu_number_in_words

from .conftest import login_member, register
from .test_sync import change, push

S = "/api/v1/school"


def _school(acc, name="Shree Prathmik Shala"):
    r = acc.post("/api/v1/data/schools", json={"fields": {"name_en": name, "name_gu": "શ્રી પ્રાથમિક શાળા"}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _student(acc, school_id, gr, **kw):
    body = {
        "school_id": school_id,
        "gr_number": gr,
        "name_en": kw.pop("name_en", f"Student {gr}"),
        "name_gu": "વિદ્યાર્થી",
        "date_of_birth": "2014-03-25",
        "admission_date": "2020-06-15",
        "admission_standard": "1",
        "current_standard": "5",
        "division": "A",
        **kw,
    }
    return acc.post(f"{S}/students", json=body)


# ------------------------------------------------------------------- words
def test_date_in_words_english_and_gujarati():
    assert date_in_words(dt.date(2010, 6, 15), "en") == "Fifteenth June Two Thousand Ten"
    assert date_in_words(dt.date(2014, 3, 25), "en") == "Twenty-Fifth March Two Thousand Fourteen"
    assert date_in_words(dt.date(1998, 12, 31), "en") == "Thirty-First December Nineteen Ninety-Eight"
    assert date_in_words(dt.date(2010, 6, 15), "gu") == "પંદર જૂન બે હજાર દસ"
    assert date_in_words(dt.date(2014, 3, 25), "gu") == "પચ્ચીસ માર્ચ બે હજાર ચૌદ"
    assert date_in_words(dt.date(1998, 12, 1), "gu") == "એક ડિસેમ્બર ઓગણીસસો અઠ્ઠાણું"
    assert date_in_words(dt.date(2001, 1, 2), "gu") == "બે જાન્યુઆરી બે હજાર એક"
    assert gu_number_in_words(125430) == "એક લાખ પચ્ચીસ હજાર ચારસો ત્રીસ"
    assert date_in_words(None) == ""
    # every day of the month has a word in both languages
    for d in range(1, 32):
        assert date_in_words(dt.date(2025, 1, d), "gu").split()[0]
        assert date_in_words(dt.date(2025, 1, d), "en").split()[0]


def test_helpers():
    assert sorted(["10", "2", "10A", "1"], key=gr_sort_key) == ["1", "2", "10", "10A"]
    assert academic_year_for(dt.date(2026, 6, 1)) == "2026-27"
    assert academic_year_for(dt.date(2027, 5, 31)) == "2026-27"


# ------------------------------------------------------------------ master
def test_gr_unique_per_school(owner):
    a, b = _school(owner), _school(owner, "Other School")
    assert _student(owner, a, "101").status_code == 201
    dup = _student(owner, a, "101")
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "duplicate"
    assert _student(owner, b, "101").status_code == 201  # same GR in another school is fine
    s2 = _student(owner, a, "102").json()
    r = owner.patch(f"{S}/students/{s2['id']}", json={"gr_number": "101"})
    assert r.status_code == 409
    assert s2["date_of_birth_words_gu"] == "પચ્ચીસ માર્ચ બે હજાર ચૌદ"


def test_aadhaar_encrypted_and_masked(client, owner):
    sid = _school(owner)
    st = _student(owner, sid, "1", aadhaar="123456789012").json()
    assert st["aadhaar"] == "123456789012"
    viewer = login_member(client, owner, "viewer")
    v = viewer.get(f"{S}/students/{st['id']}").json()["student"]
    assert v["aadhaar"] == "••••••••9012"
    data_entry = login_member(client, owner, "data_entry")
    r = data_entry.patch(f"{S}/students/{st['id']}", json={"aadhaar": "999999999999"})
    assert r.status_code == 403  # needs student.sensitive.write
    assert viewer.post(f"{S}/students/{st['id']}/certificates", json={"kind": "bonafide"}).status_code == 403
    # stored encrypted at rest
    from sqlalchemy import text

    with client.app.state.engine.connect() as conn:
        raw = conn.execute(text("SELECT aadhaar FROM students")).scalar()
    assert raw and "123456789012" not in raw


def test_tenant_and_school_scoping(client, owner):
    a, b = _school(owner), _school(owner, "B")
    sa = _student(owner, a, "1").json()
    sb = _student(owner, b, "1").json()
    clerk_a = login_member(client, owner, "clerk", school_ids=[a])
    ids = [x["id"] for x in clerk_a.get(f"{S}/students").json()["items"]]
    assert ids == [sa["id"]]
    assert clerk_a.get(f"{S}/students/{sb['id']}").status_code == 404
    assert _student(clerk_a, b, "2").status_code == 403
    assert clerk_a.get(f"{S}/gr-register", params={"school_id": b}).status_code == 403
    other = register(client, org="Another Trust")
    assert other.get(f"{S}/students/{sa['id']}").status_code == 404
    assert other.get(f"{S}/students").json()["total"] == 0


# ------------------------------------------------------------ certificates
def test_lc_serial_freeze_and_status(client, owner):
    sid = _school(owner)
    owner.post(
        f"{S}/academic-years",
        json={"school_id": sid, "label": "2025-26", "start_date": "2025-06-01", "end_date": "2026-05-31"},
    )
    s1 = _student(owner, sid, "1", aadhaar="123456789012").json()
    s2 = _student(owner, sid, "2").json()
    body = {
        "kind": "lc",
        "issue_date": "2026-04-30",
        "leaving_date": "2026-04-30",
        "leaving_reason": "Parents moved",
        "progress": "Good",
        "conduct": "Good",
    }
    c1 = owner.post(f"{S}/students/{s1['id']}/certificates", json=body)
    assert c1.status_code == 201, c1.text
    c1 = c1.json()
    assert c1["certificate_number"] == "LC/2025-26/0001" and c1["notice_gu"]
    assert c1["snapshot"]["student"]["date_of_birth_words_en"] == "Twenty-Fifth March Two Thousand Fourteen"
    c2 = owner.post(f"{S}/students/{s2['id']}/certificates", json=body).json()
    assert c2["serial_number"] == 2
    # a new academic year restarts the series (fallback June-May label)
    s3 = _student(owner, sid, "3").json()
    c3 = owner.post(f"{S}/students/{s3['id']}/certificates", json={**body, "issue_date": "2026-07-01"}).json()
    assert c3["certificate_number"] == "LC/2026-27/0001"

    st = owner.get(f"{S}/students/{s1['id']}").json()["student"]
    assert st["status"] == "left" and st["left_date"] == "2026-04-30"
    # frozen: the master changes, the certificate does not; no edits, no deletes, no second original
    owner.patch(f"{S}/students/{s1['id']}", json={"name_en": "Renamed"})
    assert owner.get(f"{S}/certificates/{c1['id']}").json()["snapshot"]["student"]["name_en"] == "Student 1"
    r = owner.patch(f"/api/v1/data/students/{c1['id']}", json={"fields": {}})
    assert r.status_code == 404  # not exposed through the generic data API
    [res] = push(owner, change("student_certificate", c1["id"], c1["version"], {"conduct": "Bad"}))
    assert res["status"] == "rejected" and res["error"]["code"] == "locked"
    again = owner.post(f"{S}/students/{s1['id']}/certificates", json=body)
    assert again.status_code == 400 and again.json()["error"]["code"] == "lc_already_issued"
    # HTML preview shows the masked Aadhaar and the date in words
    html = owner.get(f"{S}/certificates/{c1['id']}/html").text
    assert "••••••••9012" in html and "123456789012" not in html and "પચ્ચીસ માર્ચ" in html


def test_duplicate_lc(owner):
    sid = _school(owner)
    s = _student(owner, sid, "7").json()
    c = owner.post(
        f"{S}/students/{s['id']}/certificates",
        json={"kind": "lc", "issue_date": "2026-05-01", "leaving_date": "2026-05-01", "leaving_reason": "Transfer"},
    ).json()
    assert owner.post(f"{S}/certificates/{c['id']}/duplicate", json={"reason": "x"}).status_code == 422
    d = owner.post(f"{S}/certificates/{c['id']}/duplicate", json={"reason": "Original lost by parent"})
    assert d.status_code == 201, d.text
    d = d.json()
    assert d["is_duplicate"] and d["copy_number"] == 1 and d["original_id"] == c["id"]
    assert d["certificate_number"] == c["certificate_number"]
    html = owner.get(f"{S}/certificates/{d['id']}/html").text
    assert "DUPLICATE" in html and "Original lost by parent" in html
    d2 = owner.post(f"{S}/certificates/{d['id']}/duplicate", json={"reason": "Lost again"}).json()
    assert d2["copy_number"] == 2 and d2["original_id"] == c["id"]
    gr = owner.get(f"{S}/gr-register", params={"school_id": sid}).json()["rows"]
    assert gr[0]["lc_number"] == c["certificate_number"]


def test_bonafide_and_character(owner):
    sid = _school(owner)
    s = _student(owner, sid, "9").json()
    b = owner.post(f"{S}/students/{s['id']}/certificates", json={"kind": "bonafide", "purpose": "Scholarship"})
    assert b.status_code == 201, b.text
    assert b.json()["certificate_number"].startswith("BC/") and b.json()["standard_studying"] == "5 A"
    assert "bonafide student" in owner.get(f"{S}/certificates/{b.json()['id']}/html").text
    ch = owner.post(f"{S}/students/{s['id']}/certificates", json={"kind": "character", "conduct": "Very good"})
    assert ch.status_code == 201 and "Very good" in owner.get(f"{S}/certificates/{ch.json()['id']}/html").text
    assert owner.get(f"{S}/students/{s['id']}").json()["student"]["status"] == "studying"
    assert len(owner.get(f"{S}/certificates", params={"school_id": sid}).json()) == 2


@pytest.mark.skipif(chromium_path() is None, reason="Chromium not installed")
def test_certificate_pdf(owner):
    pytest.importorskip("playwright")
    sid = _school(owner)
    s = _student(owner, sid, "11").json()
    c = owner.post(f"{S}/students/{s['id']}/certificates", json={"kind": "bonafide"}).json()
    r = owner.get(f"{S}/certificates/{c['id']}/pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and b"NotoSansGujarati" in r.content


# --------------------------------------------------------------- registers
def test_gr_register_order_and_export(owner):
    sid = _school(owner)
    for gr in ("10", "2", "1"):
        _student(owner, sid, gr)
    rows = owner.get(f"{S}/gr-register", params={"school_id": sid}).json()["rows"]
    assert [r["gr_number"] for r in rows] == ["1", "2", "10"]
    r = owner.get(f"{S}/gr-register/export", params={"school_id": sid, "lang": "en"})
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws.cell(row=3, column=1).value == "G.R. No."
    assert [ws.cell(row=i, column=1).value for i in (4, 5, 6)] == ["1", "2", "10"]
    assert ws.cell(row=4, column=8).value == dt.datetime(2014, 3, 25)


def test_attendance_totals(client, owner):
    sid = _school(owner)
    a = _student(owner, sid, "1", roll_number=1).json()
    b = _student(owner, sid, "2", roll_number=2).json()
    _student(owner, sid, "3", current_standard="6")  # another class
    teacher = login_member(client, owner, "teacher")
    g = teacher.get(
        f"{S}/attendance", params={"school_id": sid, "on_date": "2026-11-02", "standard": "5", "division": "A"}
    )
    assert [x["id"] for x in g.json()["students"]] == [a["id"], b["id"]] and g.json()["day"] is None

    def mark(day, marks, holiday=False):
        r = teacher.client.put(
            f"{S}/attendance",
            json={
                "school_id": sid,
                "on_date": day,
                "standard": "5",
                "division": "A",
                "marks": marks,
                "holiday": holiday,
            },
            headers=teacher.headers,
        )
        assert r.status_code == 200, r.text

    mark("2026-11-02", {a["id"]: "P", b["id"]: "A"})
    mark("2026-11-03", {a["id"]: "P", b["id"]: "P"})
    mark("2026-11-03", {a["id"]: "A", b["id"]: "P"})  # correction updates the same day
    mark("2026-11-04", {}, holiday=True)
    bad = teacher.client.put(
        f"{S}/attendance",
        json={"school_id": sid, "on_date": "2026-11-05", "standard": "5", "division": "A", "marks": {a["id"]: "X"}},
        headers=teacher.headers,
    )
    assert bad.status_code == 400
    reg = owner.get(
        f"{S}/attendance/monthly", params={"school_id": sid, "month": "2026-11", "standard": "5", "division": "A"}
    ).json()
    assert reg["working_days"] == [2, 3] and reg["holidays"] == [4]
    rows = {r["id"]: r for r in reg["students"]}
    assert (rows[a["id"]]["present"], rows[a["id"]]["absent"]) == (1, 1)
    assert (rows[b["id"]]["present"], rows[b["id"]]["absent"]) == (1, 1)
    assert reg["daily_present"] == {"2": 1, "3": 1} and reg["total_present"] == 2 and reg["total_absent"] == 2
    x = owner.get(
        f"{S}/attendance/monthly/export",
        params={"school_id": sid, "month": "2026-11", "standard": "5", "division": "A"},
    )
    assert x.status_code == 200 and x.content.startswith(b"PK")


def test_inward_outward_numbering_and_export(client, owner):
    sid = _school(owner)
    clerk = login_member(client, owner, "clerk")

    def add(direction, day, subject):
        r = clerk.post(
            f"{S}/correspondence",
            json={"school_id": sid, "direction": direction, "entry_date": day, "party": "DPEO", "subject": subject},
        )
        assert r.status_code == 201, r.text
        return r.json()

    assert add("inward", "2026-01-05", "Circular")["serial_number"] == 1
    assert add("inward", "2026-02-05", "Letter")["serial_number"] == 2
    assert add("outward", "2026-02-06", "Reply")["serial_number"] == 1
    assert add("inward", "2027-01-02", "New year")["serial_number"] == 1
    rows = clerk.get(f"{S}/correspondence", params={"school_id": sid, "direction": "inward", "year": 2026}).json()
    assert [r["serial_number"] for r in rows] == [2, 1]
    r = owner.patch(f"{S}/correspondence/{rows[0]['id']}", json={"file_number": "F-12"})
    assert r.json()["file_number"] == "F-12"
    x = clerk.get(f"{S}/correspondence/export", params={"school_id": sid, "direction": "inward", "year": 2026})
    ws = load_workbook(io.BytesIO(x.content)).active
    assert [ws.cell(row=i, column=4).value for i in (4, 5)] == ["Circular", "Letter"]
    teacher = login_member(client, owner, "teacher")
    assert teacher.get(f"{S}/correspondence", params={"school_id": sid}).status_code == 403


def test_student_sync_push_rejects_duplicate_gr(owner):
    import uuid

    sid = _school(owner)
    _student(owner, sid, "50")
    res = push(owner, change("student", uuid.uuid4(), 0, {"school_id": sid, "gr_number": "50", "name_en": "X"}))
    assert res[0]["status"] == "rejected" and res[0]["error"]["code"] == "duplicate"


def test_certificate_with_word_template(owner):
    from docx import Document

    doc = Document()
    doc.add_paragraph("{{certificate.certificate_number}} {{student.name_gu}} GR {{student.gr_number}}")
    doc.add_paragraph("DOB {{student.date_of_birth | date}} {{student.date_of_birth_words_en}}")
    buf = io.BytesIO()
    doc.save(buf)
    tpl = owner.post(
        "/api/v1/documents/templates/docx",
        data={"name_en": "Our LC", "entity": "student"},
        files={"file": ("lc.docx", buf.getvalue(), "application/octet-stream")},
    ).json()["template"]
    sid = _school(owner)
    s = _student(owner, sid, "21").json()
    c = owner.post(f"{S}/students/{s['id']}/certificates", json={"kind": "bonafide"}).json()
    r = owner.post(f"{S}/certificates/{c['id']}/render", json={"template_id": tpl["id"], "format": "docx"})
    assert r.status_code == 200, r.text
    text = "\n".join(p.text for p in Document(io.BytesIO(r.content)).paragraphs)
    assert c["certificate_number"] in text and "વિદ્યાર્થી GR 21" in text
    assert "25/03/2014 Twenty-Fifth March Two Thousand Fourteen" in text
