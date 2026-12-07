"""Workflow engine: definitions (maker-checker), conditions, role gating, return, hooks,
notifications, tenant isolation, SLA."""

import datetime as dt
import uuid

import pytest

from app.workflow import engine

from .conftest import login_member, register
from .test_sync import change, push

W = "/api/v1/workflow"

STEPS = [
    {"key": "clerk_check", "name_en": "Clerk check", "name_gu": "કારકુન ચકાસણી", "role": "clerk", "sla_days": 2},
    {
        "key": "hm_approval",
        "name_en": "Headmaster approval",
        "role": "headmaster",
        "condition": "amount > 10000",
        "sla_days": 5,
    },
]


@pytest.fixture
def team(client, owner):
    return {
        "owner": owner,
        "clerk": login_member(client, owner, "clerk"),
        "clerk2": login_member(client, owner, "clerk"),
        "hm": login_member(client, owner, "headmaster"),
        "admin": login_member(client, owner, "admin"),
    }


def _definition(team, steps=STEPS, key="form_review", approve=True):
    r = team["admin"].post(
        f"{W}/definitions",
        json={"key": key, "entity": "form_submission", "name_en": "Form review", "definition": {"steps": steps}},
    )
    assert r.status_code == 201, r.text
    d = r.json()
    if approve:
        r = team["hm"].post(f"{W}/definitions/{d['id']}/approve", json={"note": "Checked delegation"})
        assert r.status_code == 200, r.text
        d = r.json()
    return d


def _submission(acc, amount):
    owner_form = acc.post(
        "/api/v1/data/form-definitions",
        json={"fields": {"key": f"f{uuid.uuid4().hex[:6]}", "title_en": "Advance request", "definition": {}}},
    )
    assert owner_form.status_code == 201, owner_form.text
    r = acc.post(
        "/api/v1/data/form-submissions",
        json={"fields": {"form_id": owner_form.json()["id"], "form_version": 1, "values": {"amount": amount}}},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _start(acc, sub_id):
    r = acc.post(f"{W}/instances", json={"entity": "form_submission", "record_id": sub_id})
    assert r.status_code == 201, r.text
    return r.json()


def _open_task(inst):
    return next(t for t in inst["tasks"] if t["status"] == "open")


def _act(acc, task_id, action="approve", comment=None):
    return acc.post(f"{W}/tasks/{task_id}/act", json={"action": action, "comment": comment})


def test_definition_approval_maker_checker(team):
    d = _definition(team, approve=False)
    assert d["status"] == "draft"
    r = team["admin"].post(f"{W}/definitions/{d['id']}/approve", json={"note": "my own draft"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "maker_checker"
    assert team["clerk"].post(f"{W}/definitions/{d['id']}/approve", json={"note": "no rights"}).status_code == 403
    r = team["hm"].post(f"{W}/definitions/{d['id']}/approve", json={"note": "Checked delegation"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    # approved definitions are frozen; a change is a new version which retires the old on approval
    r = team["admin"].patch(f"{W}/definitions/{d['id']}", json={"name_en": "Changed"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "locked"
    n = team["admin"].post(f"{W}/definitions/{d['id']}/new-version").json()
    assert n["def_version"] == 2 and n["status"] == "draft"
    r = team["owner"].post(f"{W}/definitions/{n['id']}/approve", json={"note": "Owner approves"})
    assert r.status_code == 200  # owner is not the last editor here
    assert team["owner"].get(f"{W}/definitions/{d['id']}").json()["status"] == "retired"
    # owner may self-approve; it is audited
    o = (
        team["owner"]
        .post(
            f"{W}/definitions",
            json={"key": "own", "entity": "form_submission", "name_en": "Own", "definition": {"steps": STEPS[:1]}},
        )
        .json()
    )
    assert team["owner"].post(f"{W}/definitions/{o['id']}/approve", json={"note": "Self ok"}).status_code == 200
    audit = team["owner"].get("/api/v1/audit", params={"entity": "workflow_definition", "record_id": o["id"]}).json()
    assert any(a["action"] == "workflow_definition.approve" and a["details"]["self_approved"] for a in audit)
    # invalid conditions, roles and entities are refused
    bad = [{**STEPS[0], "condition": "amount >"}]
    r = team["admin"].post(
        f"{W}/definitions",
        json={"key": "bad", "entity": "form_submission", "name_en": "B", "definition": {"steps": bad}},
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_condition"
    bad = [{**STEPS[0], "role": "nobody"}]
    r = team["admin"].post(
        f"{W}/definitions",
        json={"key": "bad", "entity": "form_submission", "name_en": "B", "definition": {"steps": bad}},
    )
    assert r.json()["error"]["code"] == "unknown_role"


def test_draft_definition_is_not_used(team):
    _definition(team, approve=False)
    sub = _submission(team["clerk"], 500)
    r = team["clerk"].post(f"{W}/instances", json={"entity": "form_submission", "record_id": sub})
    assert r.status_code == 400 and r.json()["error"]["code"] == "no_workflow"


def test_condition_skips_step_and_final_hook_runs(team):
    _definition(team)
    small = _submission(team["clerk"], 500)
    inst = _start(team["clerk"], small)
    assert inst["status"] == "in_progress"
    assert team["clerk"].get(f"/api/v1/data/form-submissions/{small}").json()["status"] == "submitted"
    task = _open_task(inst)
    assert task["assigned_role"] == "clerk" and task["step_key"] == "clerk_check"
    r = _act(team["clerk2"], task["id"])
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "approved"  # amount <= 10000: headmaster step skipped
    assert team["clerk"].get(f"/api/v1/data/form-submissions/{small}").json()["status"] == "approved"

    big = _submission(team["clerk"], 20000)
    inst = _start(team["clerk"], big)
    inst = _act(team["clerk2"], _open_task(inst)["id"]).json()
    assert inst["status"] == "in_progress"
    task = _open_task(inst)
    assert task["assigned_role"] == "headmaster"
    # reject needs a comment, then the hook marks the submission rejected
    assert _act(team["hm"], task["id"], "reject").json()["error"]["code"] == "comment_required"
    inst = _act(team["hm"], task["id"], "reject", "Not within the limit").json()
    assert inst["status"] == "rejected"
    assert team["clerk"].get(f"/api/v1/data/form-submissions/{big}").json()["status"] == "rejected"
    # a decided task cannot be acted on again
    assert _act(team["hm"], task["id"]).status_code == 409


def test_role_gating(client, team):
    _definition(team)
    sub = _submission(team["clerk"], 20000)
    task = _open_task(_start(team["clerk"], sub))
    r = _act(team["hm"], task["id"])
    assert r.status_code == 403 and r.json()["error"]["code"] == "wrong_role"
    de = login_member(client, team["owner"], "data_entry")
    assert _act(de, task["id"]).status_code == 403
    viewer = login_member(client, team["owner"], "viewer")
    assert _act(viewer, task["id"]).status_code == 403
    sub2 = _submission(team["clerk"], 1)
    r = viewer.post(f"{W}/instances", json={"entity": "form_submission", "record_id": sub2})
    assert r.status_code == 403
    # inbox shows tasks for my role only
    assert [t["id"] for t in team["clerk2"].get(f"{W}/inbox").json()["tasks"]] == [task["id"]]
    assert team["hm"].get(f"{W}/inbox").json()["tasks"] == []
    assert len(team["owner"].get(f"{W}/inbox", params={"all_roles": True}).json()["tasks"]) == 1
    # actions not allowed at a step are refused
    steps = [{**STEPS[0], "actions": ["approve", "comment"]}]
    _definition(team, steps=steps, key="narrow")
    sub3 = _submission(team["clerk"], 1)
    r = team["clerk"].post(
        f"{W}/instances", json={"entity": "form_submission", "record_id": sub3, "definition_key": "narrow"}
    )
    t3 = _open_task(r.json())
    r = _act(team["clerk2"], t3["id"], "reject", "no")
    assert r.status_code == 403 and r.json()["error"]["code"] == "action_not_allowed"
    # tasks cannot be moved by a sync push
    [res] = push(team["owner"], change("workflow_task", t3["id"], t3["version"], {"status": "done"}))
    assert res["status"] == "rejected"


def test_submitter_cannot_approve(team):
    _definition(team)
    sub = _submission(team["clerk"], 500)
    inst = _start(team["clerk"], sub)
    task = _open_task(inst)
    view = team["clerk"].get(f"{W}/tasks/{task['id']}").json()
    assert view["can_act"] is False
    r = _act(team["clerk"], task["id"])
    assert r.status_code == 403 and r.json()["error"]["code"] == "maker_checker"
    # comments are still allowed for the submitter's role
    assert _act(team["clerk"], task["id"], "comment", "Attached the bill").status_code == 200
    assert team["clerk2"].get(f"{W}/tasks/{task['id']}").json()["can_act"] is True
    # the owner may decide their own submission; it is audited
    sub2 = _submission(team["owner"], 500)
    t2 = _open_task(_start(team["owner"], sub2))
    assert _act(team["owner"], t2["id"]).json()["status"] == "approved"
    audit = team["owner"].get("/api/v1/audit", params={"entity": "form_submission", "record_id": sub2}).json()
    assert any(a["action"] == "workflow.approve" and a["details"].get("self_decided") for a in audit)


def test_return_to_previous_step_and_resubmit(team):
    _definition(team)
    sub = _submission(team["clerk"], 20000)
    inst = _start(team["clerk"], sub)
    inst = _act(team["clerk2"], _open_task(inst)["id"]).json()
    hm_task = _open_task(inst)
    assert _act(team["hm"], hm_task["id"], "return").json()["error"]["code"] == "comment_required"
    inst = _act(team["hm"], hm_task["id"], "return", "Attach the bill").json()
    back = _open_task(inst)
    assert back["step_key"] == "clerk_check" and back["assignee_user_id"] == team["clerk2"].user_id
    assert {t["status"] for t in inst["tasks"] if t["id"] == hm_task["id"]} == {"returned"}
    # back at the first step: sending back again returns the record to the submitter
    inst = _act(team["clerk2"], back["id"], "return", "Please attach the bill").json()
    assert inst["status"] == "returned"
    assert team["clerk"].get(f"/api/v1/data/form-submissions/{sub}").json()["status"] == "returned"
    assert team["clerk2"].post(f"{W}/instances/{inst['id']}/resubmit", json={}).status_code == 403
    r = team["clerk"].post(f"{W}/instances/{inst['id']}/resubmit", json={"comment": "Bill attached"})
    assert r.status_code == 200 and r.json()["status"] == "in_progress"
    assert _open_task(r.json())["step_key"] == "clerk_check"
    actions = [h["action"] for h in r.json()["history"]]
    assert actions[0] == "submit" and "return" in actions and actions[-1] == "resubmit"


def test_assignee_only_after_return(team):
    _definition(team)
    sub = _submission(team["clerk"], 20000)
    inst = _act(team["clerk2"], _open_task(_start(team["owner"], sub))["id"]).json()
    inst = _act(team["hm"], _open_task(inst)["id"], "return", "Recheck").json()
    back = _open_task(inst)
    clerk3_like = team["clerk"]  # same role, different user
    r = _act(clerk3_like, back["id"])
    assert r.status_code == 403 and r.json()["error"]["code"] == "not_assignee"
    assert _act(team["clerk2"], back["id"]).status_code == 200


def test_notifications_and_unread_count(team):
    _definition(team)
    hm, clerk, clerk2 = team["hm"], team["clerk"], team["clerk2"]
    assert hm.get(f"{W}/notifications/unread-count").json() == {"unread": 0}
    sub = _submission(clerk, 20000)
    inst = _start(clerk, sub)
    assert clerk2.get(f"{W}/notifications/unread-count").json()["unread"] == 1
    assert clerk.get(f"{W}/notifications/unread-count").json()["unread"] == 1  # same role
    assert hm.get(f"{W}/notifications/unread-count").json()["unread"] == 0
    inst = _act(clerk2, _open_task(inst)["id"]).json()
    [n] = hm.get(f"{W}/notifications").json()
    assert (
        n["kind"] == "task_assigned" and "Headmaster approval" in n["title_en"] and n["link"].startswith("/workflow/")
    )
    _act(hm, _open_task(inst)["id"])
    mine = clerk.get(f"{W}/notifications", params={"unread": True}).json()
    assert any(x["kind"] == "decided" and x["title_en"].startswith("Approved") for x in mine)
    # marking read: only my own notifications
    assert clerk.post(f"{W}/notifications/{n['id']}/read").status_code == 404
    assert hm.post(f"{W}/notifications/{n['id']}/read").json()["read_at"]
    assert hm.get(f"{W}/notifications/unread-count").json()["unread"] == 0
    assert clerk.post(f"{W}/notifications/read-all").json()["marked"] == 2
    assert clerk.get(f"{W}/notifications/unread-count").json()["unread"] == 0


def test_tenant_isolation(client, team):
    _definition(team)
    sub = _submission(team["clerk"], 20000)
    inst = _start(team["clerk"], sub)
    task = _open_task(inst)
    other = register(client, org="Other School")
    assert other.get(f"{W}/tasks/{task['id']}").status_code == 404
    assert other.get(f"{W}/instances/{inst['id']}").status_code == 404
    assert _act(other, task["id"]).status_code == 404
    assert other.get(f"{W}/inbox", params={"all_roles": True}).json()["tasks"] == []
    assert other.get(f"{W}/definitions").json() == []
    assert other.get(f"{W}/notifications/unread-count").json()["unread"] == 0
    r = other.post(f"{W}/instances", json={"entity": "form_submission", "record_id": sub})
    assert r.status_code == 404
    # the other tenant cannot start using this tenant's definitions either
    own = _submission(other, 1)
    r = other.post(f"{W}/instances", json={"entity": "form_submission", "record_id": own})
    assert r.json()["error"]["code"] == "no_workflow"


def test_sla_overdue(team, monkeypatch):
    _definition(team)
    sub = _submission(team["clerk"], 500)
    task = _open_task(_start(team["clerk"], sub))
    assert task["due_date"] == (dt.date.today() + dt.timedelta(days=2)).isoformat()
    tasks = team["clerk2"].get(f"{W}/inbox").json()["tasks"]
    assert tasks[0]["overdue"] is False
    assert team["clerk2"].get(f"{W}/inbox", params={"overdue": True}).json()["tasks"] == []
    monkeypatch.setattr(engine, "today", lambda: dt.date.today() + dt.timedelta(days=3))
    tasks = team["clerk2"].get(f"{W}/inbox", params={"overdue": True}).json()["tasks"]
    assert [t["id"] for t in tasks] == [task["id"]] and tasks[0]["overdue"] is True


def test_condition_error_and_duplicate_start(team):
    _definition(team, steps=[{**STEPS[0], "condition": "missing_field > 1"}], key="broken")
    sub = _submission(team["clerk"], 500)
    r = team["clerk"].post(f"{W}/instances", json={"entity": "form_submission", "record_id": sub})
    assert r.status_code == 422 and r.json()["error"]["code"] == "condition_error"
    _definition(team, steps=STEPS[:1], key="ok_one")
    body = {"entity": "form_submission", "record_id": sub, "definition_key": "ok_one"}
    assert team["clerk"].post(f"{W}/instances", json=body).status_code == 201
    r = team["clerk"].post(f"{W}/instances", json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_in_workflow"
    # with two approved workflows for one entity, a key is needed
    r = team["clerk"].post(
        f"{W}/instances", json={"entity": "form_submission", "record_id": _submission(team["clerk"], 1)}
    )
    assert r.json()["error"]["code"] == "ambiguous_workflow"


def test_import_sample_is_draft(team):
    r = team["admin"].post(f"{W}/definitions/import-sample")
    assert r.status_code == 201, r.text
    rows = r.json()
    assert {d["entity"] for d in rows} == {"leave_application", "form_submission"}
    assert all(d["status"] == "draft" and "VERIFY" in d["definition"]["description_en"] for d in rows)
    meta = team["clerk"].get(f"{W}/meta").json()
    assert {"form_submission", "leave_application", "service_event", "pension_case"} <= {
        e["key"] for e in meta["entities"]
    }
