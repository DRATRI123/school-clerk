"""Pension rule packs, cases, overrides, maker-checker, locking and calendar."""

import datetime as dt
import json
import uuid
from pathlib import Path

import pytest

from app.pension.engine import analyze_pack, compute_case
from app.pension.rules import PackDefinition

from .conftest import login_member

SAMPLE = json.loads(
    (Path(__file__).parent.parent / "app/pension/packs/gujarat_ops_sample.json").read_text(encoding="utf-8")
)
P = "/api/v1/pension"


def sample_pack() -> PackDefinition:
    return PackDefinition.model_validate(SAMPLE["definition"])


MASTER = {
    "employee": {"date_of_birth": "1968-03-14", "basic_pay": "56100"},
    "service": {"first_appointment_date": "1995-07-01", "non_qualifying_days": 90, "pending_entries": 0},
    "case": {"retirement_type": "superannuation"},
}


# ------------------------------------------------------------------ engine
def test_sample_pack_is_valid_and_computes():
    pack = sample_pack()
    assert analyze_pack(pack) == []
    r = compute_case(
        pack,
        {"da_percent": "58", "earned_leave_days": "300", "commutation_percent": "40", "commutation_factor": "8.194"},
        {},
        MASTER,
        {},
    )
    assert r.ok, r.errors
    v = r.values
    assert v["retirement_date"] == "2026-03-31"  # last day of the month of the 58th birthday
    assert v["qualifying_years"] == "30.5"
    assert v["pension"] == "28050"  # 50% of 56,100
    assert v["commuted_pension"] == "11220"
    assert v["reduced_pension"] == "16830"
    assert v["gratuity_emoluments"] == "88638"  # 56,100 + 58% DA
    assert v["retirement_gratuity"] == "1351730"  # 88,638 × 61 half-years ÷ 4
    assert v["leave_encashment"] == "886380"  # 88,638 ÷ 30 × 300
    assert v["total_lump_sum"] == str(1103240 + 1351730 + 886380)
    assert "commutation_application" in r.missing_documents and "service_verification" not in r.missing_documents


def test_override_recalculates_dependants_and_is_traced():
    pack = sample_pack()
    base = compute_case(pack, {"da_percent": "58"}, {}, MASTER, {})
    o = {"qualifying_months": {"value": "120", "reason": "Verified service book"}}
    r = compute_case(pack, {"da_percent": "58"}, o, MASTER, {})
    assert base.values["qualifying_years"] == "30.5" and r.values["qualifying_years"] == "10"
    assert r.values["pension"] == "14025"  # 50% × 56,100 × 10/20
    assert any(t.get("field") == "qualifying_months" and t.get("override") for t in r.trace)


def test_below_minimum_service_no_pension_and_rule_values_are_data():
    pack = sample_pack()
    master = {**MASTER, "service": {**MASTER["service"], "first_appointment_date": "2020-01-01"}}
    r = compute_case(pack, {"da_percent": "50"}, {}, master, {})
    assert r.values["pension_eligible"] is False and r.values["pension"] == "0"
    # change a parameter in the pack data, not in code
    d = json.loads(json.dumps(SAMPLE["definition"]))
    next(p for p in d["parameters"] if p["key"] == "superannuation_age")["value"] = 60
    r = compute_case(PackDefinition.model_validate(d), {"da_percent": "50"}, {}, MASTER, {})
    assert r.values["retirement_date"] == "2028-03-31"


def test_pack_errors_are_reported():
    d = json.loads(json.dumps(SAMPLE["definition"]))
    d["rules"][0]["formula"] = "RETIREMENT_DATE(date_of_birth, unknown_param)"
    d["rules"].append({"key": "loop_a", "label_en": "a", "formula": "loop_b + 1"})
    d["rules"].append({"key": "loop_b", "label_en": "b", "formula": "loop_a + 1"})
    errs = analyze_pack(PackDefinition.model_validate(d))
    codes = {e["code"] for e in errs}
    assert "unknown_field" in codes or any("unknown_param" in e["message"] for e in errs)
    assert "circular_reference" in codes


# --------------------------------------------------------------------- API
def _employee(owner, **fields):
    data = {
        "name_en": "Suresh Mehta",
        "name_gu": "સુરેશ મહેતા",
        "date_of_birth": "1968-03-14",
        "basic_pay": "56100",
        "pension_scheme": "OPS",
        "appointment_date": "1995-07-01",
        **fields,
    }
    r = owner.post("/api/v1/data/employees", json={"fields": data})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _service(owner, emp, event_type, start, end=None, **details):
    r = owner.post(
        "/api/v1/data/service-events",
        json={
            "fields": {
                "employee_id": emp,
                "event_type": event_type,
                "effective_date": start,
                "end_date": end,
                "details": details,
                "status": "approved",
            }
        },
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.fixture
def approved_pack(client, owner):
    r = owner.post(f"{P}/packs/import-sample")
    assert r.status_code == 201, r.text
    pack = r.json()
    assert pack["status"] == "draft" and pack["analysis_errors"] == []
    hm = login_member(client, owner, "headmaster")
    r = hm.post(f"{P}/packs/{pack['id']}/approve", json={"note": "Checked against GCS Pension Rules 2002"})
    assert r.status_code == 200, r.text
    return r.json()


def test_case_requires_approved_pack(owner):
    emp = _employee(owner)
    r = owner.post(f"{P}/cases", json={"employee_id": emp})
    assert r.status_code == 400 and r.json()["error"]["code"] == "no_rule_pack"
    draft = owner.post(f"{P}/packs/import-sample").json()
    r = owner.post(f"{P}/cases", json={"employee_id": emp, "rule_pack_id": draft["id"]})
    assert r.status_code == 403
    # a draft can still be tried without creating a case
    r = owner.post(f"{P}/packs/{draft['id']}/try", json={"employee_id": emp, "inputs": {"da_percent": "58"}})
    assert r.status_code == 200 and r.json()["values"]["retirement_date"] == "2026-03-31"
    assert r.json()["pack_status"] == "draft" and "not a sanction" in r.json()["notice_en"]


def test_pack_approval_rules_and_freeze(client, owner):
    pack = owner.post(f"{P}/packs/import-sample").json()
    clerk = login_member(client, owner, "clerk")
    assert clerk.post(f"{P}/packs/{pack['id']}/approve", json={"note": "looks fine"}).status_code == 403
    # a clerk cannot flip the status through a plain edit or sync either
    r = owner.patch(f"{P}/packs/{pack['id']}", json={"name_en": "Edited by owner"})
    assert r.status_code == 200
    hm = login_member(client, owner, "headmaster")
    # headmaster edits, so the headmaster cannot also approve
    assert hm.patch(f"{P}/packs/{pack['id']}", json={"name_en": "HM edit"}).status_code == 200
    r = hm.post(f"{P}/packs/{pack['id']}/approve", json={"note": "self check"})
    assert r.status_code == 403
    r = owner.post(f"{P}/packs/{pack['id']}/approve", json={"note": "Verified against GRs"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    # approved packs are frozen; changes go into a new version
    r = owner.patch(f"{P}/packs/{pack['id']}", json={"name_en": "changed"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "locked"
    r = owner.post(f"{P}/packs/{pack['id']}/new-version")
    assert r.status_code == 201 and r.json()["pack_version"] == 2 and r.json()["status"] == "draft"


def test_invalid_pack_rejected_and_unapprovable(owner):
    bad = json.loads(json.dumps(SAMPLE))
    bad["key"] = "broken"
    bad["definition"]["rules"][0]["formula"] = "nope_field + 1"
    r = owner.post(f"{P}/packs", json=bad)
    assert r.status_code == 201 and r.json()["analysis_errors"]
    r = owner.post(f"{P}/packs/{r.json()['id']}/approve", json={"note": "approve anyway"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "rule_pack_errors"
    bad["definition"]["rules"] = []
    assert owner.post(f"{P}/packs", json=bad).status_code == 422


def test_case_lifecycle(client, owner, approved_pack):
    emp = _employee(owner)
    _service(owner, emp, "appointment", "1995-07-01")
    _service(owner, emp, "leave", "2001-01-01", "2001-03-31", leave_type="EOL")  # 90 days, non-qualifying
    _service(owner, emp, "training", "2005-05-01", "2005-05-10")
    clerk = login_member(client, owner, "clerk")
    r = clerk.post(f"{P}/cases", json={"employee_id": emp, "inputs": {"da_percent": "58"}})
    assert r.status_code == 201, r.text
    case = r.json()
    res = case["result"]
    assert res["values"]["appointment_date"] == "1995-07-01"
    assert res["values"]["non_qualifying_days"] == "90"
    assert res["values"]["qualifying_years"] == "30.5"
    assert [p["days"] for p in res["non_qualifying_periods"]] == [90]
    assert res["rule_pack"]["status"] == "approved" and res["notice_gu"]

    # override needs a reason; then dependants change
    url = f"{P}/cases/{case['id']}"
    r = clerk.post(f"{url}/override", json={"key": "qualifying_months", "value": 240})
    assert r.status_code == 400 and r.json()["error"]["code"] == "reason_required"
    r = clerk.post(f"{url}/override", json={"key": "qualifying_months", "value": 240, "reason": "Per verified SB"})
    assert r.status_code == 200 and r.json()["result"]["values"]["qualifying_years"] == "20"
    assert r.json()["overrides"]["qualifying_months"]["reason"] == "Per verified SB"
    assert clerk.post(f"{url}/override", json={"key": "nope", "value": 1, "reason": "xxxxx"}).status_code == 400
    r = clerk.post(f"{url}/override", json={"key": "qualifying_months", "value": None})
    assert r.json()["result"]["values"]["qualifying_years"] == "30.5"

    # verification is blocked by missing documents
    hm = login_member(client, owner, "headmaster")
    r = hm.post(f"{url}/verify")
    assert r.status_code == 400 and r.json()["error"]["code"] == "documents_missing"
    missing = r.json()["error"]["details"]["missing"]
    assert "pension_forms" in missing and "commutation_application" not in missing
    checklist = {k: {"received": True} for k in missing}
    r = clerk.patch(url, json={"checklist": checklist})
    assert r.status_code == 200 and r.json()["result"]["missing_documents"] == []
    # the preparer cannot verify their own case
    assert clerk.post(f"{url}/verify").status_code == 403
    r = hm.post(f"{url}/verify")
    assert r.status_code == 200, r.text
    verified = r.json()
    assert verified["status"] == "verified" and verified["verified_by"] == hm.user_id
    assert verified["result"]["values"]["pension"] == "28050"

    # verified cases are frozen, even if the employee master changes later
    assert clerk.patch(url, json={"remarks": "late edit"}).status_code == 403
    owner.patch(f"/api/v1/data/employees/{emp}", json={"fields": {"basic_pay": "60000"}})
    assert owner.get(url).json()["result"]["values"]["pension"] == "28050"
    # reopening needs pension.verify and a reason; then figures follow the master again
    assert clerk.post(f"{url}/reopen", json={"reason": "pay revised"}).status_code == 403
    r = hm.post(f"{url}/reopen", json={"reason": "Pay revised"})
    assert r.status_code == 200 and r.json()["status"] == "draft"
    assert r.json()["result"]["values"]["pension"] == "30000"

    audit = owner.get("/api/v1/audit", params={"entity": "pension_case"}).json()
    assert {"pension_case.override", "pension_case.verify", "pension_case.reopen"} <= {a["action"] for a in audit}


def test_calendar(client, owner, approved_pack):
    today = dt.date.today()
    _employee(owner, name_en="Soon", date_of_birth=f"{today.year - 58}-{today.month:02d}-15")
    _employee(owner, name_en="Later", date_of_birth=f"{today.year - 40}-01-15")
    fixed = (today.replace(day=1) + dt.timedelta(days=70)).replace(day=1) - dt.timedelta(days=1)
    _employee(owner, name_en="Stored", date_of_birth="1990-01-01", retirement_date=fixed.isoformat())
    cal = owner.get(f"{P}/calendar", params={"months": 12}).json()
    names = {e["name_en"]: e for m in cal["months"] for e in m["employees"]}
    assert set(names) == {"Soon", "Stored"}
    assert names["Soon"]["date_source"] == "rule_pack" and names["Stored"]["date_source"] == "record"
    viewer = login_member(client, owner, "viewer")
    assert viewer.get(f"{P}/calendar").status_code == 403


def test_pension_tenant_isolation(client, owner, approved_pack):
    from .conftest import register

    other = register(client)
    assert other.get(f"{P}/packs/{approved_pack['id']}").status_code == 404
    assert other.get(f"{P}/packs").json() == []
    emp = _employee(owner)
    case = owner.post(f"{P}/cases", json={"employee_id": emp, "inputs": {"da_percent": "50"}}).json()
    assert other.get(f"{P}/cases/{case['id']}").status_code == 404
    assert other.post(f"{P}/cases", json={"employee_id": emp}).status_code == 404
    assert uuid.UUID(case["id"])


def test_pension_document_context(owner, approved_pack):
    import io

    from docx import Document

    emp = _employee(owner)
    case = owner.post(f"{P}/cases", json={"employee_id": emp, "inputs": {"da_percent": "58"}}).json()
    doc = Document()
    doc.add_paragraph("{{employee.name_gu}} પેન્શન ₹{{pension.pension}} ({{pension.pension|words}})")
    buf = io.BytesIO()
    doc.save(buf)
    tpl = owner.post(
        "/api/v1/documents/templates/docx",
        files={"file": ("p.docx", buf.getvalue())},
        data={"name_en": "Pension sheet"},
    ).json()["template"]
    r = owner.post("/api/v1/documents/generate", json={"template_id": tpl["id"], "pension_case_id": case["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["missing_fields"] == []
    content = owner.get(r.json()["download_url"]).content
    text = "\n".join(p.text for p in Document(io.BytesIO(content)).paragraphs)
    assert "સુરેશ મહેતા" in text and "28050" in text


def test_sync_cannot_change_frozen_records(client, owner, approved_pack):
    from .test_sync import change, push

    # approved pack: a device cannot edit it
    [res] = push(owner, change("rule_pack", approved_pack["id"], approved_pack["version"], {"name_en": "x"}))
    assert res["status"] == "rejected" and res["error"]["code"] == "locked"
    # a clerk cannot mark a case verified from a device
    emp = _employee(owner)
    case = owner.post(f"{P}/cases", json={"employee_id": emp, "inputs": {"da_percent": "50"}}).json()
    clerk = login_member(client, owner, "clerk")
    [res] = push(clerk, change("pension_case", case["id"], case["version"], {"status": "verified"}))
    assert res["status"] == "rejected" and res["error"]["code"] == "forbidden"
