"""Row-level visibility (owner-only notifications, private reports, school scope) on every
read path, and server-assigned register numbers for records created offline."""

import threading
import uuid

import pytest

from app.core.db import scoped_session
from app.core.permissions import ALL
from app.school_admin import numbering
from app.sync.service import Actor, NotFound, RecordService

from .conftest import PG_URL, login_member
from .test_sync import change, push
from .test_sync import node as offline_node  # noqa: F401  (pytest fixture)

S = "/api/v1/school"
R = "/api/v1/reports"
D = "/api/v1/data"


def _svc(app, acc, s, perms=ALL, role=None):
    return RecordService(s, Actor(uuid.UUID(acc.user_id), frozenset(perms), role=role))


def _session(app, acc):
    return scoped_session(
        app.state.sessionmaker, tenant_id=uuid.UUID(acc.tenant_id), workspace_id=uuid.UUID(acc.workspace_id)
    )


def _notify(app, owner, user_id, title):
    with _session(app, owner) as s:
        svc = _svc(app, owner, s, ALL | {"workflow.engine"})
        n = svc.create("notification", {"user_id": user_id, "kind": "task_assigned", "title_en": title})
        return str(n.id)


def _pull_all(acc, since=0, limit=None):
    changes, cursor, pages = [], since, 0
    while True:
        params = {"since": cursor, **({"limit": limit} if limit else {})}
        page = acc.get("/api/v1/sync/pull", params=params).json()
        changes += page["changes"]
        assert page["cursor"] >= cursor
        cursor = page["cursor"]
        pages += 1
        assert pages < 100, "pull never finished"
        if not page["has_more"]:
            return changes, cursor


def _ids(changes, entity):
    return {c["id"] for c in changes if c["entity"] == entity and c["op"] != "revoke"}


# ------------------------------------------------------------ notifications
def test_notifications_of_one_user_are_not_pulled_or_listed_by_another(app, client, owner):
    a = login_member(client, owner, "clerk")
    b = login_member(client, owner, "clerk")
    na = _notify(app, owner, a.user_id, "For A")
    nb = _notify(app, owner, b.user_id, "For B")

    changes, _ = _pull_all(b)
    assert _ids(changes, "notification") == {nb}
    assert na not in str(changes)
    assert [n["id"] for n in b.get("/api/v1/workflow/notifications").json()] == [nb]
    # reports run on notifications: only my rows
    r = b.post(f"{R}/run", json={"query": {"entity": "notification", "columns": [{"field": "title_en"}]}})
    assert r.status_code == 200 and [x["title_en"] for x in r.json()["rows"]] == ["For B"]
    # service level: get and query
    with _session(app, b) as s:
        svc = _svc(app, b, s, frozenset({"workflow.read"}))
        with pytest.raises(NotFound):
            svc.get("notification", na)
        assert [str(x.id) for x in s.scalars(svc.query("notification"))] == [nb]
    # even the workspace owner does not read other people's notifications
    assert _ids(_pull_all(owner)[0], "notification") == set()


def test_pull_cursor_moves_past_hidden_rows(app, client, owner):
    a = login_member(client, owner, "clerk")
    b = login_member(client, owner, "clerk")
    start = b.get("/api/v1/sync/status").json()["latest_cursor"]
    for i in range(5):
        _notify(app, owner, a.user_id, f"A{i}")
    latest = b.get("/api/v1/sync/status").json()["latest_cursor"]
    page = b.get("/api/v1/sync/pull", params={"since": start, "limit": 2}).json()
    assert page["changes"] == [] and page["has_more"] and page["cursor"] == start + 2
    changes, cursor = _pull_all(b, since=start, limit=2)
    assert changes == [] and cursor == latest
    # a visible row after the hidden ones is still delivered
    mine = _notify(app, owner, b.user_id, "B")
    changes, _ = _pull_all(b, since=cursor, limit=2)
    assert _ids(changes, "notification") == {mine}


# ------------------------------------------------------------ private reports
DEFINITION = {"entity": "school", "columns": [{"field": "name_en"}]}


def test_private_report_hidden_on_every_read_path(app, client, owner):
    a = login_member(client, owner, "clerk")
    b = login_member(client, owner, "clerk")
    rid = a.post(f"{R}/saved", json={"name_en": "Secret Payroll", "definition": DEFINITION}).json()["id"]

    assert rid in _ids(_pull_all(a)[0], "report_definition")
    changes, _ = _pull_all(b)
    assert rid not in str(changes)
    assert b.get(f"{R}/saved/{rid}").status_code == 404
    assert b.post(f"{R}/run", json={"report_id": rid}).status_code == 404
    assert b.get(f"{R}/search", params={"q": "Secret"}).json()["results"] == []
    assert b.get(f"{D}/report-definitions/{rid}").status_code == 404  # not a generic collection
    with _session(app, b) as s:
        svc = _svc(app, b, s, frozenset({"report.read", "report.design"}), role="clerk")
        with pytest.raises(NotFound):
            svc.get("report_definition", rid)
        assert s.scalars(svc.query("report_definition")).all() == []
    # a push against the hidden row is rejected without echoing its data
    [res] = push(b, change("report_definition", rid, 1, {"name_en": "Hijack"}))
    assert res["status"] == "rejected" and res["error"]["code"] == "not_found" and "record" not in res
    assert a.get(f"{R}/saved/{rid}").json()["name_en"] == "Secret Payroll"


def test_report_owner_rules_for_sync_writes(client, owner):
    a = login_member(client, owner, "clerk")
    b = login_member(client, owner, "accountant")
    shared = a.post(f"{R}/saved", json={"name_en": "Shared", "shared": True, "definition": DEFINITION}).json()
    sid = shared["id"]
    assert sid in _ids(_pull_all(b)[0], "report_definition")  # shared: visible
    # another designer may see it but not change it, through the API or a push
    assert b.patch(f"{R}/saved/{sid}", json={"name_en": "X"}).status_code == 403
    [res] = push(b, change("report_definition", sid, shared["version"], {"name_en": "X"}))
    assert res["status"] == "rejected" and res["error"]["code"] == "forbidden"
    # the workspace owner may (as the reports API allows) but cannot take ownership
    [res] = push(owner, change("report_definition", sid, shared["version"], {"name_en": "Renamed"}))
    assert res["status"] == "applied", res
    [res] = push(owner, change("report_definition", sid, res["version"], {"owner_id": owner.user_id}))
    assert res["status"] == "rejected" and res["error"]["code"] == "immutable"
    # pushes cannot create reports for somebody else; without an owner the pusher owns it
    [res] = push(b, change("report_definition", uuid.uuid4(), 0, {**_rep("Forged"), "owner_id": a.user_id}))
    assert res["status"] == "rejected" and res["error"]["code"] == "forbidden"
    [res] = push(b, change("report_definition", uuid.uuid4(), 0, _rep("Offline")))
    assert res["status"] == "applied" and res["record"]["owner_id"] == b.user_id
    assert {x["name_en"]: x["is_mine"] for x in b.get(f"{R}/saved").json()}["Offline"] is True


def _rep(name):
    return {"name_en": name, "entity": "school", "definition": DEFINITION, "shared": False}


def test_report_made_private_is_revoked_from_other_devices(client, owner):
    a = login_member(client, owner, "clerk")
    b = login_member(client, owner, "data_entry")
    rep = a.post(f"{R}/saved", json={"name_en": "Was shared", "shared": True, "definition": DEFINITION}).json()
    never = a.post(f"{R}/saved", json={"name_en": "Never shared", "definition": DEFINITION}).json()
    changes, cursor = _pull_all(b)
    assert rep["id"] in _ids(changes, "report_definition")
    assert a.patch(f"{R}/saved/{rep['id']}", json={"shared": False}).status_code == 200
    changes, _ = _pull_all(b, since=cursor)
    assert changes == [
        {"seq": changes[0]["seq"], "entity": "report_definition", "id": rep["id"], "op": "revoke", "data": None}
    ]
    assert never["id"] not in str(_pull_all(b)[0])  # never visible: not even its id


# -------------------------------------------------------------- school scope
def test_school_scoped_member_does_not_pull_other_schools_employee_rows(client, owner):
    s1 = owner.post(f"{D}/schools", json={"fields": {"name_en": "A"}}).json()["id"]
    s2 = owner.post(f"{D}/schools", json={"fields": {"name_en": "B"}}).json()["id"]
    e1 = owner.post(f"{D}/employees", json={"fields": {"name_en": "In A", "school_id": s1}}).json()["id"]
    e2 = owner.post(f"{D}/employees", json={"fields": {"name_en": "In B", "school_id": s2}}).json()["id"]
    ev = {}
    for e in (e1, e2):
        r = owner.post(
            f"{D}/service-events",
            json={"fields": {"employee_id": e, "event_type": "increment", "effective_date": "2025-07-01"}},
        )
        ev[e] = r.json()["id"]
    clerk = login_member(client, owner, "clerk", school_ids=[s1])
    changes, _ = _pull_all(clerk)
    assert _ids(changes, "service_event") == {ev[e1]}
    assert _ids(changes, "employee") == {e1}
    items = clerk.get(f"{D}/service-events").json()["items"]
    assert [x["id"] for x in items] == [ev[e1]]
    assert clerk.get(f"{D}/service-events/{ev[e2]}").status_code == 404
    # a conflict on the other school's record is not shown either
    [res] = push(owner, change("service_event", ev[e2], 0, {"remarks": "late edit"}))
    assert res["status"] == "conflict"
    assert owner.get("/api/v1/sync/conflicts").json()
    assert clerk.get("/api/v1/sync/conflicts").json() == []
    assert clerk.get(f"/api/v1/sync/conflicts/{res['conflict_id']}").status_code == 404


# ---------------------------------------------------- server-assigned numbers
def _school_with_students(owner, n=2):
    sid = owner.post(f"{D}/schools", json={"fields": {"name_en": "Shala"}}).json()["id"]
    owner.post(
        f"{S}/academic-years",
        json={"school_id": sid, "label": "2025-26", "start_date": "2025-06-01", "end_date": "2026-05-31"},
    )
    students = []
    for i in range(n):
        r = owner.post(
            f"{S}/students",
            json={"school_id": sid, "gr_number": str(i + 1), "name_en": f"S{i}", "admission_date": "2020-06-15"},
        )
        assert r.status_code == 201, r.text
        students.append(r.json()["id"])
    return sid, students


def _offline_cert(school_id, student_id, kind="bonafide", serial=1, **kw):
    return {
        "student_id": student_id,
        "school_id": school_id,
        "kind": kind,
        "academic_year": "1999-00",  # a wrong year from the device is corrected too
        "serial_number": serial,
        "copy_number": 0,
        "certificate_number": f"BC/1999-00/{serial:04d}",
        "issue_date": "2026-01-10",
        "status": "issued",
        **kw,
    }


def test_certificate_pushed_offline_gets_the_server_number(owner):
    sid, (st1, st2) = _school_with_students(owner)
    online = owner.post(f"{S}/students/{st1}/certificates", json={"kind": "bonafide", "issue_date": "2026-01-05"})
    assert online.json()["certificate_number"] == "BC/2025-26/0001"
    rid = uuid.uuid4()
    [res] = push(owner, change("student_certificate", rid, 0, _offline_cert(sid, st2, serial=1)))
    assert res["status"] == "applied", res
    rec = res["record"]
    assert (rec["serial_number"], rec["academic_year"], rec["certificate_number"]) == (2, "2025-26", "BC/2025-26/0002")
    pulled = [c for c in _pull_all(owner)[0] if c["id"] == str(rid)]
    assert pulled[0]["data"]["certificate_number"] == "BC/2025-26/0002"
    # numbers never change afterwards (locked once issued)
    [res] = push(owner, change("student_certificate", rid, rec["version"], {"serial_number": 1}))
    assert res["status"] == "rejected"
    # an offline duplicate gets the next copy number of the original's series
    [res] = push(
        owner,
        change(
            "student_certificate",
            uuid.uuid4(),
            0,
            _offline_cert(sid, st2, serial=99, is_duplicate=True, original_id=str(rid), duplicate_reason="Lost it"),
        ),
    )
    assert res["status"] == "applied", res
    assert (res["record"]["serial_number"], res["record"]["copy_number"]) == (2, 1)
    # one LC per student also holds for pushes
    lc = _offline_cert(sid, st1, kind="lc", leaving_date="2026-01-10", leaving_reason="Moved")
    assert push(owner, change("student_certificate", uuid.uuid4(), 0, lc))[0]["status"] == "applied"
    [res] = push(owner, change("student_certificate", uuid.uuid4(), 0, lc))
    assert res["status"] == "rejected" and "already issued" in res["error"]["message"]


def test_two_offline_devices_get_distinct_sequential_numbers(client, owner, monkeypatch):
    sid, (st1, st2) = _school_with_students(owner)
    clerk = login_member(client, owner, "clerk")
    # both devices were offline and both picked serial 1
    [r1] = push(owner, change("student_certificate", uuid.uuid4(), 0, _offline_cert(sid, st1)), device="d1")
    [r2] = push(clerk, change("student_certificate", uuid.uuid4(), 0, _offline_cert(sid, st2)), device="d2")
    assert [r1["record"]["serial_number"], r2["record"]["serial_number"]] == [1, 2]

    # a writer that read the maximum before a concurrent insert committed retries with the next number
    real = numbering.current_max
    calls = []

    def stale_once(session, column, *where):
        calls.append(1)
        return real(session, column, *where) - (1 if len(calls) == 1 else 0)

    monkeypatch.setattr(numbering, "current_max", stale_once)
    [r3] = push(clerk, change("student_certificate", uuid.uuid4(), 0, _offline_cert(sid, st2, serial=1)))
    assert r3["status"] == "applied" and r3["record"]["serial_number"] == 3 and len(calls) == 2


def test_correspondence_numbered_by_the_server(client, owner):
    sid = owner.post(f"{D}/schools", json={"fields": {"name_en": "Shala"}}).json()["id"]
    clerk = login_member(client, owner, "clerk")
    first = clerk.post(
        f"{S}/correspondence",
        json={"school_id": sid, "direction": "inward", "entry_date": "2026-03-01", "party": "DEO", "subject": "A"},
    ).json()
    assert first["serial_number"] == 1
    offline = {
        "school_id": sid,
        "direction": "inward",
        "entry_date": "2026-03-02",
        "register_year": 1999,
        "serial_number": 1,
        "party": "BRC",
        "subject": "Offline letter",
    }
    results = [
        push(owner, change("correspondence", uuid.uuid4(), 0, offline), device="d1")[0],
        push(clerk, change("correspondence", uuid.uuid4(), 0, offline), device="d2")[0],
        push(clerk, change("correspondence", uuid.uuid4(), 0, {**offline, "direction": "outward"}))[0],
    ]
    got = [(r["record"]["direction"], r["record"]["register_year"], r["record"]["serial_number"]) for r in results]
    assert got == [("inward", 2026, 2), ("inward", 2026, 3), ("outward", 2026, 1)]
    rows = clerk.get(f"{S}/correspondence", params={"school_id": sid, "direction": "inward"}).json()
    assert [r["serial_number"] for r in rows] == [3, 2, 1]
    # a later push cannot renumber the entry
    rec = results[0]["record"]
    [res] = push(clerk, change("correspondence", rec["id"], rec["version"], {"serial_number": 7}))
    assert res["status"] == "rejected" and res["error"]["code"] == "immutable"
    [res] = push(clerk, change("correspondence", rec["id"], rec["version"], {"remarks": "filed"}))
    assert res["status"] == "applied"


def test_offline_node_adopts_the_server_number(offline_node, owner):  # noqa: F811
    node = offline_node
    from app.models import StudentCertificate

    sid, (st1, st2) = _school_with_students(owner)
    assert node.client().sync().ok  # the node now has the school and the students
    with node.session() as s:
        cert = node.records(s).create("student_certificate", _offline_cert(sid, st2, serial=1))
        cid = cert.id
    owner.post(f"{S}/students/{st1}/certificates", json={"kind": "bonafide", "issue_date": "2026-01-05"})
    report = node.client().sync()
    assert report.ok and report.pushed == 1, report
    with node.session() as s:
        assert s.get(StudentCertificate, cid).certificate_number == "BC/2025-26/0002"
        assert sorted(c.serial_number for c in s.query(StudentCertificate)) == [1, 2]


@pytest.mark.skipif(not PG_URL, reason="row locks need PostgreSQL (SCP_TEST_DATABASE_URL)")
def test_concurrent_numbering_waits_for_the_register_lock(app, owner):
    sid = owner.post(f"{D}/schools", json={"fields": {"name_en": "Shala"}}).json()["id"]
    base = {"school_id": sid, "direction": "inward", "entry_date": "2026-03-02", "party": "X", "subject": "Y"}
    first_inserted, release = threading.Event(), threading.Event()
    out = {}

    def writer(name, hold):
        with _session(app, owner) as s:
            obj = _svc(app, owner, s).create("correspondence", dict(base))
            out[name] = obj.serial_number
            if hold:
                first_inserted.set()
                release.wait(10)

    t1 = threading.Thread(target=writer, args=("a", True))
    t1.start()
    assert first_inserted.wait(10)
    t2 = threading.Thread(target=writer, args=("b", False))
    t2.start()
    t2.join(1)
    assert t2.is_alive()  # waiting for the school row lock
    release.set()
    t1.join(10)
    t2.join(10)
    assert sorted(out.values()) == [1, 2]
