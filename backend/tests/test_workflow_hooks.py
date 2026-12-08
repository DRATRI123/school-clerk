"""Workflow completion hooks for leave, service book and pension; the per-workspace
"workflow required" switch on the direct approval endpoints; auto-start; sync guard."""

import uuid

import pytest

from .conftest import login_member
from .test_leave import _emp
from .test_pension import _employee, _service
from .test_sync import change, push

W = "/api/v1/workflow"
L = "/api/v1/leave"
P = "/api/v1/pension"
HM_STEP = [{"key": "hm_approval", "name_en": "Headmaster approval", "role": "headmaster"}]


@pytest.fixture
def team(client, owner):
    return {
        "owner": owner,
        "clerk": login_member(client, owner, "clerk"),
        "clerk2": login_member(client, owner, "clerk"),
        "hm": login_member(client, owner, "headmaster"),
        "admin": login_member(client, owner, "admin"),
    }


@pytest.fixture
def leave_policy(owner):
    p = owner.post(f"{L}/policies/import-sample").json()
    assert owner.post(f"{L}/policies/{p['id']}/approve", json={"note": "Checked rules"}).status_code == 200


def _definition(team, entity, steps=HM_STEP, key=None):
    r = team["admin"].post(
        f"{W}/definitions",
        json={"key": key or f"{entity}_wf", "entity": entity, "name_en": entity, "definition": {"steps": steps}},
    )
    assert r.status_code == 201, r.text
    r = team["hm"].post(f"{W}/definitions/{r.json()['id']}/approve", json={"note": "Checked delegation"})
    assert r.status_code == 200, r.text
    return r.json()


def _act(acc, task_id, action="approve", comment=None):
    return acc.post(f"{W}/tasks/{task_id}/act", json={"action": action, "comment": comment})


def _status(acc, entity, record_id):
    r = acc.get(f"{W}/records/{entity}", params={"record_id": record_id})
    assert r.status_code == 200, r.text
    return r.json()


def _opening(acc, emp, days, on="2024-12-31", kind="opening"):
    r = acc.post(
        f"{L}/adjustments",
        json={
            "employee_id": emp,
            "leave_type": "el",
            "kind": kind,
            "on_date": on,
            "days": days,
            "reason": "Leave account entry",
        },
    )
    assert r.status_code == 201, r.text


def _apply(acc, emp, frm="2025-04-01", to="2025-04-10"):
    r = acc.post(f"{L}/applications", json={"employee_id": emp, "leave_type": "el", "from_date": frm, "to_date": to})
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------------------------- leave
def test_leave_hook_approves_and_posts_to_service_book(team, leave_policy):
    _definition(team, "leave_application")
    emp = _emp(team["owner"])
    _opening(team["clerk"], emp, 20)
    app = _apply(team["clerk"], emp)
    assert app["workflow_instance_id"]  # auto-started on submit
    st = _status(team["clerk"], "leave_application", app["id"])
    assert st["required"] is True
    rec = st["records"][app["id"]]
    assert rec["status"] == "in_progress" and rec["assigned_role"] == "headmaster" and rec["task_id"]

    # the direct endpoints give way to the workflow
    r = team["hm"].post(f"{L}/applications/{app['id']}/approve", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "workflow_required"
    r = team["hm"].post(f"{L}/applications/{app['id']}/reject", json={"note": "Not now"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "workflow_required"

    r = _act(team["hm"], rec["task_id"], comment="Sanctioned")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"
    a = team["clerk"].get(f"{L}/applications", params={"employee_id": emp}).json()[0]
    assert a["status"] == "approved" and a["decided_by"] == team["hm"].user_id and a["decision_note"] == "Sanctioned"
    ev = team["owner"].get(f"/api/v1/data/service-events/{a['service_event_id']}").json()
    assert ev["event_type"] == "leave" and ev["status"] == "approved"
    data = team["owner"].get(f"{L}/employees/{emp}", params={"as_of": "2025-06-01"}).json()
    assert next(t for t in data["types"] if t["key"] == "el")["balance"] == "25"


def test_leave_hook_rejects(team, leave_policy):
    _definition(team, "leave_application")
    emp = _emp(team["owner"])
    _opening(team["clerk"], emp, 20)
    app = _apply(team["clerk"], emp)
    task = _status(team["clerk"], "leave_application", app["id"])["records"][app["id"]]["task_id"]
    r = _act(team["hm"], task, "reject", "Exams in April")
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    a = team["clerk"].get(f"{L}/applications", params={"employee_id": emp}).json()[0]
    assert a["status"] == "rejected" and a["decision_note"] == "Exams in April"


def test_hook_failure_keeps_task_open(team, leave_policy):
    _definition(team, "leave_application")
    emp = _emp(team["owner"])
    _opening(team["clerk"], emp, 20)
    app = _apply(team["clerk"], emp)  # 10 of 35 days
    task = _status(team["clerk"], "leave_application", app["id"])["records"][app["id"]]["task_id"]
    _opening(team["clerk"], emp, -30, "2025-03-01", "adjustment")  # balance now 5: too little at final approval
    r = _act(team["hm"], task, comment="ok")
    assert r.status_code == 400 and r.json()["error"]["code"] == "insufficient_balance"
    assert r.json()["error"]["details"]["task_kept_open"] is True
    t = team["hm"].get(f"{W}/tasks/{task}").json()
    assert t["status"] == "open" and t["instance"]["status"] == "in_progress" and t["can_act"] is True
    a = team["clerk"].get(f"{L}/applications", params={"employee_id": emp}).json()[0]
    assert a["status"] == "submitted" and a["service_event_id"] is None
    # once the balance is corrected the same task can be approved
    _opening(team["clerk"], emp, 30, "2025-03-02", "adjustment")
    r = _act(team["hm"], task, comment="ok now")
    assert r.status_code == 200 and r.json()["status"] == "approved"


def test_owner_bypass_is_audited_and_others_cannot_bypass(team, leave_policy):
    _definition(team, "leave_application")
    emp = _emp(team["owner"])
    _opening(team["clerk"], emp, 20)
    app = _apply(team["clerk"], emp)
    inst_id = app["workflow_instance_id"]
    r = team["hm"].post(f"{L}/applications/{app['id']}/approve", params={"bypass_workflow": True}, json={})
    assert r.status_code == 403 and r.json()["error"]["code"] == "bypass_owner_only"
    r = team["owner"].post(f"{L}/applications/{app['id']}/approve", params={"bypass_workflow": True}, json={})
    assert r.status_code == 422 and r.json()["error"]["code"] == "bypass_reason_required"
    r = team["owner"].post(
        f"{L}/applications/{app['id']}/approve",
        params={"bypass_workflow": True, "bypass_reason": "Approver on long leave"},
        json={},
    )
    assert r.status_code == 200 and r.json()["status"] == "approved", r.text
    audit = team["owner"].get("/api/v1/audit", params={"entity": "leave_application", "record_id": app["id"]}).json()
    bypass = [a for a in audit if a["action"] == "workflow.bypass"]
    assert bypass and bypass[0]["details"]["action"] == "approve" and bypass[0]["details"]["instance_id"] == inst_id
    assert bypass[0]["details"]["reason"] == "Approver on long leave"
    # the open workflow was withdrawn, so no stale task is left
    assert team["owner"].get(f"{W}/instances/{inst_id}").json()["status"] == "cancelled"


def test_no_definition_behaviour_unchanged(team, leave_policy):
    # a draft definition does not switch anything on
    r = team["admin"].post(
        f"{W}/definitions",
        json={"key": "lv", "entity": "leave_application", "name_en": "Leave", "definition": {"steps": HM_STEP}},
    )
    assert r.status_code == 201
    emp = _emp(team["owner"])
    _opening(team["clerk"], emp, 20)
    app = _apply(team["clerk"], emp)
    assert "workflow_instance_id" not in app
    st = _status(team["clerk"], "leave_application", app["id"])
    assert st["required"] is False and st["records"] == {}
    r = team["hm"].post(f"{L}/applications/{app['id']}/approve", json={"order_number": "RJA/1"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    # service events can still be created approved and approved directly
    ev = _service(team["owner"], emp, "training", "2020-01-01", "2020-01-05")
    assert team["owner"].get(f"/api/v1/data/service-events/{ev}").json()["status"] == "approved"
    sub = (
        team["clerk"]
        .post(
            "/api/v1/data/service-events",
            json={
                "fields": {
                    "employee_id": emp,
                    "event_type": "training",
                    "effective_date": "2021-01-01",
                    "status": "submitted",
                }
            },
        )
        .json()
    )
    assert team["hm"].post(f"/api/v1/data/service-events/{sub['id']}/approve").json()["status"] == "approved"


def test_sample_leave_workflow_delegates_to_clerk_step(team, leave_policy):
    """The sample leave workflow: a clerk step decides leave of up to 10 days."""
    imported = team["owner"].post(f"{W}/definitions/import-sample").json()
    d = next(x for x in imported if x["entity"] == "leave_application")
    assert team["hm"].post(f"{W}/definitions/{d['id']}/approve", json={"note": "Checked"}).status_code == 200
    emp = _emp(team["owner"])
    _opening(team["clerk"], emp, 20)
    app = _apply(team["clerk"], emp, "2025-04-01", "2025-04-05")
    rec = _status(team["clerk"], "leave_application", app["id"])["records"][app["id"]]
    assert rec["step_key"] == "clerk_check"
    assert _act(team["clerk"], rec["task_id"]).json()["error"]["code"] == "maker_checker"
    r = _act(team["clerk2"], rec["task_id"])
    assert r.status_code == 200 and r.json()["status"] == "approved", r.text
    a = team["clerk"].get(f"{L}/applications", params={"employee_id": emp}).json()[0]
    assert a["status"] == "approved" and a["decided_by"] == team["clerk2"].user_id


# ------------------------------------------------------------ service book
def test_service_event_hook_auto_start_return_and_approve(team):
    _definition(team, "service_event")
    emp = _emp(team["owner"])
    r = team["clerk"].post(
        "/api/v1/data/service-events",
        json={
            "fields": {
                "employee_id": emp,
                "event_type": "training",
                "effective_date": "2021-01-01",
                "status": "submitted",
            }
        },
    )
    assert r.status_code == 201, r.text
    ev = r.json()
    rec = _status(team["clerk"], "service_event", ev["id"])["records"][ev["id"]]
    assert rec["status"] == "in_progress"
    r = team["hm"].post(f"/api/v1/data/service-events/{ev['id']}/approve")
    assert r.status_code == 409 and r.json()["error"]["code"] == "workflow_required"
    # sent back -> draft; resubmitted -> submitted
    r = _act(team["hm"], rec["task_id"], "return", "Attach the order")
    assert r.json()["status"] == "returned"
    assert team["clerk"].get(f"/api/v1/data/service-events/{ev['id']}").json()["status"] == "draft"
    r = team["clerk"].post(f"{W}/instances/{rec['instance_id']}/resubmit", json={"comment": "Attached"})
    assert r.status_code == 200, r.text
    assert team["clerk"].get(f"/api/v1/data/service-events/{ev['id']}").json()["status"] == "submitted"
    task = _status(team["clerk"], "service_event", ev["id"])["records"][ev["id"]]["task_id"]
    r = _act(team["hm"], task)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    got = team["clerk"].get(f"/api/v1/data/service-events/{ev['id']}").json()
    assert got["status"] == "approved" and got["approved_by"] == team["hm"].user_id
    # a draft entry does not start a workflow
    d = (
        team["clerk"]
        .post(
            "/api/v1/data/service-events",
            json={
                "fields": {
                    "employee_id": emp,
                    "event_type": "training",
                    "effective_date": "2022-01-01",
                    "status": "draft",
                }
            },
        )
        .json()
    )
    assert _status(team["clerk"], "service_event", d["id"])["records"] == {}


# ----------------------------------------------------------------- pension
@pytest.fixture
def approved_pack(client, owner):
    pack = owner.post(f"{P}/packs/import-sample").json()
    hm = login_member(client, owner, "headmaster")
    r = hm.post(f"{P}/packs/{pack['id']}/approve", json={"note": "Checked against rules"})
    assert r.status_code == 200, r.text
    return r.json()


def test_pension_hook_verifies_with_same_checks(team, approved_pack):
    _definition(team, "pension_case")
    emp = _employee(team["owner"])
    _service(team["owner"], emp, "appointment", "1995-07-01")
    r = team["clerk"].post(f"{P}/cases", json={"employee_id": emp, "inputs": {"da_percent": "58"}})
    assert r.status_code == 201, r.text
    case = r.json()
    rec = _status(team["clerk"], "pension_case", case["id"])["records"][case["id"]]
    assert rec["status"] == "in_progress"
    r = team["hm"].post(f"{P}/cases/{case['id']}/verify")
    assert r.status_code == 409 and r.json()["error"]["code"] == "workflow_required"
    # same document check as the direct endpoint: the task stays open
    r = _act(team["hm"], rec["task_id"])
    assert r.status_code == 400 and r.json()["error"]["code"] == "documents_missing"
    missing = r.json()["error"]["details"]["missing"]
    assert team["hm"].get(f"{W}/tasks/{rec['task_id']}").json()["status"] == "open"
    r = team["clerk"].patch(f"{P}/cases/{case['id']}", json={"checklist": {k: {"received": True} for k in missing}})
    assert r.status_code == 200
    r = _act(team["hm"], rec["task_id"])
    assert r.status_code == 200 and r.json()["status"] == "approved", r.text
    got = team["clerk"].get(f"{P}/cases/{case['id']}").json()
    assert got["status"] == "verified" and got["verified_by"] == team["hm"].user_id


# -------------------------------------------------------------------- sync
def test_sync_push_and_plain_edits_cannot_bypass(team, leave_policy):
    emp = _emp(team["owner"])
    # without a workflow an owner may still record an approved service event from a device
    [res] = push(
        team["owner"],
        change(
            "service_event",
            uuid.uuid4(),
            0,
            {"employee_id": emp, "event_type": "x", "effective_date": "2020-01-01", "status": "approved"},
        ),
    )
    assert res["status"] == "applied"

    _definition(team, "leave_application")
    _definition(team, "service_event")
    _opening(team["clerk"], emp, 20)
    app = _apply(team["clerk"], emp)
    [res] = push(team["hm"], change("leave_application", app["id"], app["version"], {"status": "approved"}))
    assert res["status"] == "rejected" and res["error"]["code"] == "workflow_required"
    [res] = push(team["owner"], change("leave_application", app["id"], app["version"], {"status": "rejected"}))
    assert res["status"] == "rejected" and res["error"]["code"] == "workflow_required"
    # service events: neither a device create nor a plain edit may set approved
    [res] = push(
        team["owner"],
        change(
            "service_event",
            uuid.uuid4(),
            0,
            {"employee_id": emp, "event_type": "x", "effective_date": "2020-01-01", "status": "approved"},
        ),
    )
    assert res["status"] == "rejected" and res["error"]["code"] == "workflow_required"
    ev = (
        team["clerk"]
        .post(
            "/api/v1/data/service-events",
            json={
                "fields": {
                    "employee_id": emp,
                    "event_type": "training",
                    "effective_date": "2021-01-01",
                    "status": "draft",
                }
            },
        )
        .json()
    )
    r = team["owner"].patch(f"/api/v1/data/service-events/{ev['id']}", json={"fields": {"status": "approved"}})
    assert r.status_code == 409 and r.json()["error"]["code"] == "workflow_required"
    a = team["clerk"].get(f"{L}/applications", params={"employee_id": emp}).json()[0]
    assert a["status"] == "submitted"
