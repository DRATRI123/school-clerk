"""Year-end promotion with enrolment history, and the stock, library, grant and inspection registers."""

import datetime as dt
import io
import uuid
from decimal import Decimal

from openpyxl import load_workbook

from app.school_admin.certificates import academic_year_for

from .conftest import login_member, register
from .test_school_admin import S, _school, _student
from .test_sync import change, push

TODAY = dt.date.today()
CURRENT = academic_year_for(TODAY)
PREVIOUS = f"{int(CURRENT[:4]) - 1}-{CURRENT[2:4]}"
MARCH_PREVIOUS = dt.date(int(CURRENT[:4]), 3, 10)  # inside the previous academic year


def _audit(acc, entity):
    return {a["action"] for a in acc.get("/api/v1/audit", params={"entity": entity}).json()}


def _sheet(resp):
    assert resp.status_code == 200, resp.text
    return load_workbook(io.BytesIO(resp.content)).active


# ----------------------------------------------------------------- promotion
def _class_5a(owner, sid):
    a = _student(owner, sid, "1", roll_number=1, name_en="Asha").json()
    b = _student(owner, sid, "2", roll_number=2, name_en="Bharat").json()
    c = _student(owner, sid, "3", roll_number=3, name_en="Chetan").json()
    _student(owner, sid, "4", current_standard="7")  # another class
    return a, b, c


def _apply(acc, sid, items, **kw):
    body = {
        "school_id": sid,
        "from_year": PREVIOUS,
        "to_year": CURRENT,
        "standard": "5",
        "division": "A",
        "to_standard": "6",
        "to_division": "A",
        "items": items,
        **kw,
    }
    return acc.post(f"{S}/promotion/apply", json=body)


def test_promotion_batch_and_history(owner):
    sid = _school(owner)
    a, b, c = _class_5a(owner, sid)
    params = {"school_id": sid, "from_year": PREVIOUS, "to_year": CURRENT, "standard": "5", "division": "A"}
    pre = owner.get(f"{S}/promotion/preview", params=params).json()
    assert [x["id"] for x in pre["students"]] == [a["id"], b["id"], c["id"]]
    assert pre["suggested_to_standard"] == "6" and {x["suggested_result"] for x in pre["students"]} == {"promote"}

    # every student of the class needs a result
    r = _apply(owner, sid, [{"student_id": a["id"], "result": "promote"}])
    assert r.status_code == 400 and r.json()["error"]["code"] == "roster_mismatch"

    items = [
        {"student_id": a["id"], "result": "promote"},
        {"student_id": b["id"], "result": "detain", "remarks": "Long absence"},
        {"student_id": c["id"], "result": "left"},
    ]
    r = _apply(owner, sid, items)
    assert r.status_code == 201, r.text
    batch = r.json()
    assert batch["counts"] == {"promoted": 1, "detained": 1, "left": 1} and batch["status"] == "applied"

    sa = owner.get(f"{S}/students/{a['id']}").json()
    assert (sa["student"]["current_standard"], sa["student"]["division"]) == ("6", "A")
    hist = {e["academic_year"]: e for e in sa["enrolments"]}
    assert (hist[PREVIOUS]["standard"], hist[PREVIOUS]["result"]) == ("5", "promoted")
    assert (hist[CURRENT]["standard"], hist[CURRENT]["division"]) == ("6", "A")
    sb = owner.get(f"{S}/students/{b['id']}").json()
    assert sb["student"]["current_standard"] == "5"
    assert {e["academic_year"]: e["standard"] for e in sb["enrolments"]} == {PREVIOUS: "5", CURRENT: "5"}
    sc = owner.get(f"{S}/students/{c['id']}").json()
    assert sc["student"]["status"] == "left" and sc["student"]["left_date"] == f"{CURRENT[:4]}-05-31"
    assert [e["academic_year"] for e in sc["enrolments"]] == [PREVIOUS]

    # applied once only; the batch is audited and frozen
    again = _apply(owner, sid, items)
    assert again.status_code == 400 and again.json()["error"]["code"] == "already_promoted"
    assert "student.promotion" in _audit(owner, "promotion_batch")
    assert [x["id"] for x in owner.get(f"{S}/promotion/batches", params={"school_id": sid}).json()] == [batch["id"]]
    # class lists from history
    old = owner.get(
        f"{S}/enrolments", params={"school_id": sid, "academic_year": PREVIOUS, "standard": "5", "division": "A"}
    ).json()
    assert [x["id"] for x in old] == [a["id"], b["id"], c["id"]]
    new6 = owner.get(
        f"{S}/enrolments", params={"school_id": sid, "academic_year": CURRENT, "standard": "6", "division": "A"}
    ).json()
    assert [x["id"] for x in new6] == [a["id"]]
    # a correction of the promoted student's division also corrects the open (new-year) row only
    owner.patch(f"{S}/students/{a['id']}", json={"division": "B"})
    hist = {e["academic_year"]: e for e in owner.get(f"{S}/students/{a['id']}").json()["enrolments"]}
    assert (hist[PREVIOUS]["division"], hist[CURRENT]["division"]) == ("A", "B")


def test_promotion_needs_student_write(client, owner):
    sid = _school(owner)
    a, b, c = _class_5a(owner, sid)
    viewer = login_member(client, owner, "viewer")
    items = [{"student_id": x["id"], "result": "promote"} for x in (a, b, c)]
    assert _apply(viewer, sid, items).status_code == 403
    r = _apply(owner, sid, items, to_year=f"{int(CURRENT[:4]) + 1}-{int(CURRENT[2:4]) + 2:02d}")
    assert r.status_code == 400  # not the next year
    assert _apply(owner, sid, items, to_standard=None).status_code == 400


def test_attendance_register_uses_enrolment_history(client, owner):
    sid = _school(owner)
    a, b, c = _class_5a(owner, sid)

    def mark(day, standard, marks):
        r = owner.client.put(
            f"{S}/attendance",
            json={"school_id": sid, "on_date": day, "standard": standard, "division": "A", "marks": marks},
            headers=owner.headers,
        )
        assert r.status_code == 200, r.text

    mark(MARCH_PREVIOUS.isoformat(), "5", {a["id"]: "P", b["id"]: "A"})  # c not marked that day
    _apply(
        owner,
        sid,
        [{"student_id": x["id"], "result": "promote"} for x in (a, b)] + [{"student_id": c["id"], "result": "detain"}],
    )
    new = _student(owner, sid, "9", current_standard="6", roll_number=9).json()  # admitted this year

    month = MARCH_PREVIOUS.strftime("%Y-%m")
    reg = owner.get(
        f"{S}/attendance/monthly", params={"school_id": sid, "month": month, "standard": "5", "division": "A"}
    ).json()
    assert reg["academic_year"] == PREVIOUS
    # last year's 5-A as it was, although a and b are in standard 6 now
    assert [r["id"] for r in reg["students"]] == [a["id"], b["id"], c["id"]]
    six_then = owner.get(
        f"{S}/attendance/monthly", params={"school_id": sid, "month": month, "standard": "6", "division": "A"}
    ).json()
    assert six_then["students"] == []
    # a late correction of last year's attendance still accepts last year's class
    mark(MARCH_PREVIOUS.isoformat(), "5", {a["id"]: "P", b["id"]: "P", c["id"]: "P"})

    six_now = owner.get(
        f"{S}/attendance", params={"school_id": sid, "on_date": TODAY.isoformat(), "standard": "6", "division": "A"}
    ).json()
    assert [x["id"] for x in six_now["students"]] == [a["id"], b["id"], new["id"]]
    five_now = owner.get(
        f"{S}/attendance", params={"school_id": sid, "on_date": TODAY.isoformat(), "standard": "5", "division": "A"}
    ).json()
    assert [x["id"] for x in five_now["students"]] == [c["id"]]


# --------------------------------------------------------------------- stock
def _item(acc, sid, **kw):
    body = {"school_id": sid, "name_en": "Chalk box", "name_gu": "ચોક બોક્સ", "unit": "box", **kw}
    r = acc.post(f"{S}/stock/items", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _move(acc, item_id, kind, qty, day, **kw):
    return acc.post(
        f"{S}/stock/entries",
        json={"item_id": item_id, "kind": kind, "quantity": qty, "entry_date": day, **kw},
    )


def test_stock_balance_never_negative(owner):
    sid = _school(owner)
    item = _item(owner, sid)
    receipt = _move(owner, item["id"], "receipt", "10.5", "2026-04-01", voucher_number="B-12", party="Supplier")
    assert receipt.status_code == 201, receipt.text
    assert _move(owner, item["id"], "issue", "4", "2026-04-05", party="Std 5").status_code == 201
    over = _move(owner, item["id"], "issue", "7", "2026-04-06")
    assert over.status_code == 400 and over.json()["error"]["code"] == "negative_stock"
    # a back-dated issue before the receipt is refused too
    early = _move(owner, item["id"], "issue", "1", "2026-03-01")
    assert early.json()["error"]["code"] == "negative_stock"
    assert _move(owner, item["id"], "issue", "0", "2026-04-06").status_code == 422
    # removing the receipt would leave the issue uncovered
    r = owner.delete(f"{S}/stock/entries/{receipt.json()['id']}")
    assert r.status_code == 400 and r.json()["error"]["code"] == "negative_stock"

    ledger = owner.get(f"{S}/stock/items/{item['id']}").json()
    assert [e["balance"] for e in ledger["entries"]] == ["10.500", "6.500"]
    assert ledger["item"]["balance"] == "6.500"
    listed = owner.get(f"{S}/stock/items", params={"school_id": sid}).json()
    assert listed[0]["received"] == "10.500" and listed[0]["issued"] == "4.000"

    v = owner.post(
        f"{S}/stock/verifications",
        json={"item_id": item["id"], "verified_on": "2026-04-30", "physical_quantity": "6", "remarks": "1/2 box damp"},
    )
    assert v.status_code == 201, v.text
    assert v.json()["book_balance"] == "6.500" and v.json()["difference"] == "-0.500"
    dup = owner.post(
        f"{S}/stock/verifications", json={"item_id": item["id"], "verified_on": "2026-05-02", "physical_quantity": "6"}
    )
    assert dup.status_code == 409  # one verification per item and academic year


def test_ledgers_cannot_be_written_by_sync_push(owner):
    sid = _school(owner)
    item = _item(owner, sid)
    fields = {"school_id": sid, "item_id": item["id"], "kind": "issue", "entry_date": "2026-04-01", "quantity": "5"}
    [res] = push(owner, change("stock_entry", uuid.uuid4(), 0, fields))
    assert res["status"] == "rejected"
    gfields = {
        "school_id": sid,
        "scheme": "X",
        "sanction_order_number": "1",
        "sanction_date": "2026-04-01",
        "amount": "100",
    }
    [res] = push(owner, change("grant", uuid.uuid4(), 0, gfields))
    assert res["status"] == "rejected"


# ------------------------------------------------------------------- library
def _book(acc, sid, acc_no, **kw):
    body = {
        "school_id": sid,
        "accession_number": acc_no,
        "title_gu": "સરસ્વતીચંદ્ર",
        "author": "ગો. મા. ત્રિપાઠી",
        "price": "250.00",
        **kw,
    }
    return acc.post(f"{S}/library/books", json=body)


def test_accession_number_unique_per_school(owner):
    a, b = _school(owner), _school(owner, "Other")
    assert _book(owner, a, "101").status_code == 201
    dup = _book(owner, a, "101")
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "duplicate"
    assert _book(owner, b, "101").status_code == 201
    other = _book(owner, a, "102").json()
    assert owner.patch(f"{S}/library/books/{other['id']}", json={"accession_number": "101"}).status_code == 409
    assert _book(owner, a, "103", title_gu=None).status_code == 400  # a title is needed
    assert _book(owner, a, "104", isbn="not-an-isbn").status_code == 422


def test_library_issue_return_and_overdue(owner):
    sid = _school(owner)
    st = _student(owner, sid, "1").json()
    book = _book(owner, sid, "1").json()
    loan = owner.post(
        f"{S}/library/loans",
        json={
            "book_id": book["id"],
            "borrower_type": "student",
            "student_id": st["id"],
            "issue_date": "2026-11-01",
            "due_date": "2026-11-15",
        },
    )
    assert loan.status_code == 201, loan.text
    assert loan.json()["borrower_name"] == "વિદ્યાર્થી"
    again = owner.post(
        f"{S}/library/loans",
        json={
            "book_id": book["id"],
            "borrower_type": "staff",
            "borrower_name": "Teacher",
            "issue_date": "2026-11-02",
            "due_date": "2026-11-20",
        },
    )
    assert again.status_code == 400 and again.json()["error"]["code"] == "book_not_available"
    od = owner.get(f"{S}/library/overdue", params={"school_id": sid, "as_of": "2026-11-20"}).json()
    assert [x["id"] for x in od["items"]] == [loan.json()["id"]] and od["items"][0]["days_overdue"] == 5
    assert owner.get(f"{S}/library/overdue", params={"school_id": sid, "as_of": "2026-11-10"}).json()["items"] == []
    r = owner.post(f"{S}/library/loans/{loan.json()['id']}/return", json={"return_date": "2026-11-18"})
    assert r.status_code == 200 and r.json()["days_overdue"] == 3
    assert (
        owner.post(f"{S}/library/loans/{loan.json()['id']}/return", json={"return_date": "2026-11-18"}).status_code
        == 400
    )
    assert owner.get(f"{S}/library/overdue", params={"school_id": sid, "as_of": "2026-11-20"}).json()["items"] == []
    books = owner.get(f"{S}/library/books", params={"school_id": sid}).json()
    assert books[0]["status"] == "available"


# --------------------------------------------------------------------- grants
def test_grant_overspend_needs_reasoned_override(owner):
    sid = _school(owner)
    g = owner.post(
        f"{S}/grants",
        json={
            "school_id": sid,
            "scheme": "School maintenance grant",
            "financial_year": "2026-27",
            "sanction_order_number": "SSA/123/2026",
            "sanction_date": "2026-07-01",
            "amount": "10000.00",
        },
    )
    assert g.status_code == 201, g.text
    gid = g.json()["id"]

    def spend(amount, **kw):
        return owner.post(
            f"{S}/grants/{gid}/expenses",
            json={
                "expense_date": "2026-08-01",
                "voucher_number": "V-1",
                "particulars": "Paint",
                "amount": amount,
                **kw,
            },
        )

    assert spend("6000.00").status_code == 201
    over = spend("5000.00")
    assert over.status_code == 400 and over.json()["error"]["code"] == "exceeds_grant"
    assert over.json()["error"]["details"]["available"] == "4000.00"
    assert spend("5000.00", override_reason="ok").status_code == 400  # a reason, not a token
    ok = spend("5000.00", override_reason="Emergency roof repair approved by SMC resolution 4")
    assert ok.status_code == 201 and ok.json()["over_grant"] is True
    assert "grant.overspend_override" in _audit(owner, "grant_expense")
    uc = owner.get(f"{S}/grants/{gid}").json()
    assert (uc["grant"]["spent"], uc["grant"]["balance"], uc["grant"]["overspent"]) == ("11000.00", "-1000.00", True)
    assert [e["cumulative"] for e in uc["expenses"]] == ["6000.00", "11000.00"] and uc["notice_gu"]
    # the grant cannot be reduced below what was spent
    assert owner.patch(f"{S}/grants/{gid}", json={"amount": "9000"}).status_code == 400
    assert owner.patch(f"{S}/grants/{gid}", json={"amount": "12000"}).json()["balance"] == "1000.00"


# ---------------------------------------------------------------- inspections
def test_inspection_open_points(owner):
    sid = _school(owner)
    r = owner.post(
        f"{S}/inspections",
        json={
            "school_id": sid,
            "visit_date": "2026-10-05",
            "officer_name": "Shri Patel",
            "designation": "TPEO",
            "remarks": "Overall satisfactory",
            "points": ["Update GR register", "Repair toilet block", " "],
        },
    )
    assert r.status_code == 201, r.text
    ins = r.json()
    assert (ins["points_total"], ins["points_open"]) == (2, 2)
    open_pts = owner.get(f"{S}/inspections/open-points", params={"school_id": sid}).json()
    assert [p["serial"] for p in open_pts] == [1, 2] and open_pts[0]["officer_name"] == "Shri Patel"
    pid = open_pts[0]["id"]
    bad = owner.patch(f"{S}/inspection-points/{pid}", json={"status": "complied"})
    assert bad.status_code == 400  # needs the action taken
    done = owner.patch(f"{S}/inspection-points/{pid}", json={"status": "complied", "action_taken": "GR updated"})
    assert done.status_code == 200 and done.json()["compliance_date"]
    extra = owner.post(f"{S}/inspections/{ins['id']}/points", json={"point": "Display timetable"}).json()
    assert extra["serial"] == 3
    open_pts = owner.get(f"{S}/inspections/open-points", params={"school_id": sid}).json()
    assert [p["serial"] for p in open_pts] == [2, 3]
    full = owner.get(f"{S}/inspections/{ins['id']}").json()
    assert full["inspection"]["points_open"] == 2 and len(full["points"]) == 3


# -------------------------------------------------------------------- exports
def test_register_exports_have_gujarati_headers(owner):
    sid = _school(owner)
    item = _item(owner, sid)
    _move(owner, item["id"], "receipt", "5", "2026-04-01")
    _book(owner, sid, "7")
    gid = owner.post(
        f"{S}/grants",
        json={
            "school_id": sid,
            "scheme": "Library grant",
            "sanction_order_number": "L/1",
            "sanction_date": "2026-06-01",
            "amount": "5000",
        },
    ).json()["id"]
    owner.post(
        f"{S}/grants/{gid}/expenses",
        json={"expense_date": "2026-07-01", "voucher_number": "1", "particulars": "Books", "amount": "1200.50"},
    )
    owner.post(
        f"{S}/inspections",
        json={"school_id": sid, "visit_date": "2026-10-05", "officer_name": "Officer", "points": ["Point"]},
    )

    ws = _sheet(owner.get(f"{S}/stock/export", params={"school_id": sid}))
    assert ws.cell(row=3, column=1).value == "વસ્તુ" and ws.cell(row=4, column=1).value == "ચોક બોક્સ"
    assert Decimal(str(ws.cell(row=4, column=9).value)) == Decimal("5")
    ws = _sheet(owner.get(f"{S}/library/export", params={"school_id": sid}))
    assert ws.cell(row=3, column=1).value == "પરિગ્રહણ નં." and ws.cell(row=4, column=1).value == "7"
    ws = _sheet(owner.get(f"{S}/grants/export", params={"school_id": sid}))
    assert ws.cell(row=3, column=1).value == "યોજના"
    assert Decimal(str(ws.cell(row=4, column=8).value)) == Decimal("3799.5")
    ws = _sheet(owner.get(f"{S}/grants/{gid}/export", params={"school_id": sid, "lang": "en"}))
    assert ws.cell(row=3, column=1).value == "Date"
    ws = _sheet(owner.get(f"{S}/inspections/export", params={"school_id": sid}))
    assert ws.cell(row=3, column=6).value == "મુદ્દો" and ws.cell(row=4, column=6).value == "Point"
    assert "export.xlsx" in _audit(owner, "grant")


# -------------------------------------------------------------------- scoping
def test_registers_are_school_scoped(client, owner):
    a, b = _school(owner), _school(owner, "B")
    item_b = _item(owner, b)
    book_b = _book(owner, b, "1").json()
    clerk_a = login_member(client, owner, "clerk", school_ids=[a])
    for path in ("stock/items", "library/books", "grants", "inspections", "inspections/open-points"):
        assert clerk_a.get(f"{S}/{path}", params={"school_id": b}).status_code == 403, path
        assert clerk_a.get(f"{S}/{path}", params={"school_id": a}).status_code == 200, path
    assert clerk_a.get(f"{S}/stock/items/{item_b['id']}").status_code == 404
    assert _move(clerk_a, item_b["id"], "receipt", "1", "2026-04-01").status_code == 404
    assert _item(clerk_a, a)["school_id"] == a
    assert clerk_a.post(f"{S}/stock/items", json={"school_id": b, "name_en": "X", "unit": "nos"}).status_code == 403
    r = clerk_a.post(
        f"{S}/library/loans",
        json={
            "book_id": book_b["id"],
            "borrower_type": "staff",
            "borrower_name": "X",
            "issue_date": "2026-11-01",
            "due_date": "2026-11-02",
        },
    )
    assert r.status_code == 404
    teacher = login_member(client, owner, "teacher")
    assert teacher.get(f"{S}/stock/items", params={"school_id": a}).status_code == 403  # no register.read
    viewer = login_member(client, owner, "viewer")
    assert viewer.get(f"{S}/library/books", params={"school_id": a}).status_code == 200
    assert _book(viewer, a, "9").status_code == 403
    other = register(client, org="Another Trust")
    assert other.get(f"{S}/stock/items/{item_b['id']}").status_code == 404
