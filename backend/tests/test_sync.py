import uuid

import pytest
from sqlalchemy import select

from app.core.db import Base, make_engine, make_sessionmaker, scoped_session
from app.core.permissions import ALL
from app.models import Employee, OutboxEntry
from app.sync.client import HttpTransport, SyncClient, TransportError
from app.sync.service import Actor, RecordService

from .conftest import login_member


def change(entity, record_id, base, fields, op="upsert", changed=None):
    return {
        "change_id": str(uuid.uuid4()),
        "entity": entity,
        "record_id": str(record_id),
        "op": op,
        "base_version": base,
        "fields": fields,
        "changed_fields": changed,
    }


def push(acc, *changes, device="dev-1"):
    r = acc.post("/api/v1/sync/push", json={"changes": list(changes)}, headers={"X-Device-Id": device})
    assert r.status_code == 200, r.text
    return r.json()["results"]


def test_push_create_update_and_pull(owner):
    rid = uuid.uuid4()
    [res] = push(owner, change("employee", rid, 0, {"name_en": "Offline Created", "basic_pay": "30000"}))
    assert res["status"] == "applied" and res["version"] == 1
    [res] = push(owner, change("employee", rid, 1, {"designation": "Teacher"}))
    assert res["status"] == "applied" and res["version"] == 2
    page = owner.get("/api/v1/sync/pull", params={"since": 0}).json()
    [ch] = [c for c in page["changes"] if c["id"] == str(rid)]
    assert ch["version"] == 2 and ch["data"]["designation"] == "Teacher"
    assert owner.get("/api/v1/sync/pull", params={"since": page["cursor"]}).json()["changes"] == []


def test_push_is_idempotent(owner):
    c = change("employee", uuid.uuid4(), 0, {"name_en": "Once"})
    first = push(owner, c)[0]
    again = push(owner, c)[0]
    assert again["duplicate"] and again["version"] == first["version"]
    assert owner.get("/api/v1/data/employees").json()["total"] == 1


def test_concurrent_edits_to_different_fields_merge(owner):
    emp = owner.post("/api/v1/data/employees", json={"fields": {"name_en": "A", "mobile": "1"}}).json()
    owner.patch(f"/api/v1/data/employees/{emp['id']}", json={"fields": {"mobile": "2"}})  # server now v2
    [res] = push(owner, change("employee", emp["id"], 1, {"designation": "Clerk"}))  # device edited from v1
    assert res["status"] == "merged" and res["version"] == 3
    assert res["record"]["mobile"] == "2" and res["record"]["designation"] == "Clerk"


def test_concurrent_edits_to_same_field_conflict_and_resolve(owner):
    emp = owner.post("/api/v1/data/employees", json={"fields": {"name_en": "A", "mobile": "1"}}).json()
    owner.patch(f"/api/v1/data/employees/{emp['id']}", json={"fields": {"mobile": "2"}})
    [res] = push(owner, change("employee", emp["id"], 1, {"mobile": "3", "designation": "Clerk"}))
    assert res["status"] == "conflict" and res["fields"] == ["mobile"]
    # nothing from the conflicting change was applied — not even the non-conflicting field
    cur = owner.get(f"/api/v1/data/employees/{emp['id']}").json()
    assert cur["mobile"] == "2" and cur["designation"] is None and cur["version"] == 2
    conflicts = owner.get("/api/v1/sync/conflicts").json()
    row = next(r for r in conflicts[0]["comparison"] if r["field"] == "mobile")
    assert row == {"field": "mobile", "client": "3", "server": "2", "conflicting": True}
    r = owner.post(f"/api/v1/sync/conflicts/{res['conflict_id']}/resolve", json={"strategy": "client"}).json()
    assert r["record"]["mobile"] == "3" and r["record"]["designation"] == "Clerk" and r["version"] == 3
    assert owner.get("/api/v1/sync/conflicts").json() == []
    hist = owner.get(f"/api/v1/data/employees/{emp['id']}/history").json()
    assert hist[-1]["source"] == "conflict_resolution"


def test_same_value_is_not_a_conflict(owner):
    emp = owner.post("/api/v1/data/employees", json={"fields": {"name_en": "A"}}).json()
    owner.patch(f"/api/v1/data/employees/{emp['id']}", json={"fields": {"mobile": "5"}})
    [res] = push(owner, change("employee", emp["id"], 1, {"mobile": "5"}))
    assert res["status"] == "merged"


def test_strict_entities_always_need_review(owner):
    emp = owner.post("/api/v1/data/employees", json={"fields": {"name_en": "A"}}).json()
    ev = owner.post(
        "/api/v1/data/service-events",
        json={"fields": {"employee_id": emp["id"], "event_type": "increment", "effective_date": "2025-07-01"}},
    ).json()
    owner.patch(f"/api/v1/data/service-events/{ev['id']}", json={"fields": {"order_number": "A/1"}})
    [res] = push(owner, change("service_event", ev["id"], 1, {"remarks": "different field"}))
    assert res["status"] == "conflict" and res["reason"] == "concurrent_edit_strict"


def test_delete_tombstone_and_delete_vs_edit(owner):
    emp = owner.post("/api/v1/data/employees", json={"fields": {"name_en": "A"}}).json()
    [res] = push(owner, change("employee", emp["id"], 1, {}, op="delete"))
    assert res["status"] == "applied"
    page = owner.get("/api/v1/sync/pull", params={"since": 0}).json()
    [ch] = [c for c in page["changes"] if c["id"] == emp["id"]]
    assert ch["op"] == "delete" and ch["data"]["deleted_at"]
    # an offline device that edited the deleted record gets a conflict, not a silent resurrection
    [res] = push(owner, change("employee", emp["id"], 1, {"mobile": "9"}))
    assert res["status"] == "conflict" and res["reason"] == "deleted_on_server"


def test_sync_permissions(client, owner):
    viewer = login_member(client, owner, "viewer")
    r = viewer.post("/api/v1/sync/push", json={"changes": [change("employee", uuid.uuid4(), 0, {"name_en": "x"})]})
    assert r.status_code == 403
    clerk = login_member(client, owner, "data_entry")
    [res] = push(clerk, change("employee", uuid.uuid4(), 0, {"name_en": "x", "basic_pay": "1"}))
    assert res["status"] == "rejected" and res["error"]["code"] == "forbidden"
    emp = owner.post("/api/v1/data/employees", json={"fields": {"name_en": "A"}}).json()
    owner.patch(f"/api/v1/data/employees/{emp['id']}", json={"fields": {"mobile": "2"}})
    [res] = push(clerk, change("employee", emp["id"], 1, {"mobile": "3"}))
    assert (
        clerk.post(f"/api/v1/sync/conflicts/{res['conflict_id']}/resolve", json={"strategy": "client"}).status_code
        == 403
    )


# ------------------------------------------------------------ offline node --
class OfflineTransport:
    def post(self, *a, **k):
        raise TransportError("network unreachable")

    def get(self, *a, **k):
        raise TransportError("network unreachable")


@pytest.fixture
def node(tmp_path, owner, client):
    """A desktop/offline node with its own SQLite database for owner's workspace."""
    engine = make_engine(f"sqlite:///{tmp_path}/local.db")
    Base.metadata.create_all(engine)
    factory = make_sessionmaker(engine)
    tid, wid = uuid.UUID(owner.tenant_id), uuid.UUID(owner.workspace_id)
    transport = HttpTransport("http://testserver", owner.token, owner.workspace_id, "laptop-1", client=client)

    class Node:
        def session(self):
            return scoped_session(factory, tenant_id=tid, workspace_id=wid)

        def records(self, s):
            return RecordService(s, Actor(uuid.UUID(owner.user_id), ALL), mode="local")

        def client(self, t=None):
            return SyncClient(factory, tid, wid, t or transport)

    return Node()


def test_offline_node_full_cycle(node, owner):
    # 1. work offline: create and edit; nothing reaches the server
    with node.session() as s:
        emp = node.records(s).create(
            "employee", {"name_en": "Offline Teacher", "aadhaar": "999988887777", "basic_pay": "40000"}
        )
        emp_id = emp.id
        assert emp.version == 0
    with node.session() as s:
        node.records(s).update("employee", emp_id, {"designation": "Teacher"})
    offline = node.client(OfflineTransport()).sync()
    assert not offline.ok and "offline" in offline.error
    status = node.client().status()
    assert status["pending"] == 1 and status["last_success_at"] is None  # coalesced, not claimed as synced
    with node.session() as s:
        e = s.scalars(select(OutboxEntry)).one()
        assert e.attempts == 1 and e.next_attempt_at is not None
        e.next_attempt_at = None  # skip backoff for the test

    # 2. back online: pushed, confirmed, version adopted from the server
    report = node.client().sync()
    assert report.ok and report.pushed == 1, report
    server = owner.get(f"/api/v1/data/employees/{emp_id}").json()
    assert server["designation"] == "Teacher" and server["aadhaar"] == "999988887777" and server["version"] == 1
    with node.session() as s:
        assert s.get(Employee, emp_id).version == 1
    assert node.client().status()["pending"] == 0 and node.client().status()["state"] == "synced"

    # 3. a server-side edit arrives through pull
    owner.patch(f"/api/v1/data/employees/{emp_id}", json={"fields": {"mobile": "9000000000"}})
    report = node.client().sync()
    assert report.pulled >= 1
    with node.session() as s:
        assert s.get(Employee, emp_id).mobile == "9000000000"

    # 4. both sides edit the same field → conflict parked, local data kept
    owner.patch(f"/api/v1/data/employees/{emp_id}", json={"fields": {"designation": "Head Teacher"}})
    with node.session() as s:
        node.records(s).update("employee", emp_id, {"designation": "Senior Teacher"})
    report = node.client().sync()
    assert report.conflicts == 1 and report.skipped_local_pending >= 1
    with node.session() as s:
        assert s.get(Employee, emp_id).designation == "Senior Teacher"
    assert node.client().status()["conflicts"] == 1

    # 5. an authorised user resolves on the server; the node adopts the result
    [c] = owner.get("/api/v1/sync/conflicts").json()
    owner.post(f"/api/v1/sync/conflicts/{c['id']}/resolve", json={"strategy": "server"})
    report = node.client().sync()
    assert report.resolved_conflicts == 1
    with node.session() as s:
        assert s.get(Employee, emp_id).designation == "Head Teacher"
    assert node.client().status()["conflicts"] == 0


def test_outbox_stores_sensitive_values_encrypted(node):
    with node.session() as s:
        node.records(s).create("employee", {"name_en": "X", "pan": "ABCDE1234F"})
    with node.session() as s:
        e = s.scalars(select(OutboxEntry)).one()
        assert e.fields["pan"].startswith("gAAAA")


def test_pay_fields_are_reviewed_together(owner):
    emp = owner.post("/api/v1/data/employees", json={"fields": {"name_en": "A", "basic_pay": "40000"}}).json()
    owner.patch(f"/api/v1/data/employees/{emp['id']}", json={"fields": {"pay_level": "L-7"}})
    # device changed basic_pay from the old version: a different field, but the same pay group
    [res] = push(owner, change("employee", emp["id"], 1, {"basic_pay": "45000"}))
    assert res["status"] == "conflict" and res["reason"] == "concurrent_edit_strict"
    assert res["fields"] == ["basic_pay", "pay_level"]
    # a non-financial field from the same stale version still merges
    [res] = push(owner, change("employee", emp["id"], 1, {"mobile": "9"}))
    assert res["status"] == "merged"
