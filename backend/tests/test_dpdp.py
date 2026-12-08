"""DPDP data-principal requests: SLA, status workflow, access package, erasure with
second-person approval and retention bases."""

import datetime as dt
import io
import json
import uuid
import zipfile

from .conftest import login_member
from .test_sync import change, push

D = "/api/v1/data"
R = "/api/v1/dpdp/requests"


def _emp(owner, **kw):
    fields = {"name_en": "Asha Patel", "name_gu": "આશા પટેલ", "mobile": "9876543210", "email": "asha@example.com"}
    r = owner.post(f"{D}/employees", json={"fields": {**fields, **kw}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _event(owner, emp_id):
    r = owner.post(
        f"{D}/service-events",
        json={"fields": {"employee_id": emp_id, "event_type": "appointment", "effective_date": "1995-06-15"}},
    )
    assert r.status_code == 201, r.text


def _request(acc, subject_id, kind, subject="employee", **kw):
    r = acc.post(
        R,
        json={
            "subject_entity": subject,
            "subject_id": subject_id,
            "request_type": kind,
            "requester_name": "Self",
            **kw,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_access_request_sla_package_and_audit(client, owner):
    emp = _emp(owner, aadhaar="999988887777")
    _event(owner, emp)
    req = _request(owner, emp, "access", received_on="2026-11-01")
    assert req["status"] == "received" and req["sla_due_on"] == "2026-12-01"  # 30 days in the sample pack (VERIFY)
    assert req["rules_version"] and req["subject_name"] == "આશા પટેલ"
    assert req["overdue"] is (dt.date.today() > dt.date(2026, 12, 1))
    # no package before handling starts
    assert owner.get(f"{R}/{req['id']}/access-export").status_code == 409
    assert owner.post(f"{R}/{req['id']}/start").json()["status"] == "in_progress"
    r = owner.get(f"{R}/{req['id']}/access-export")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        person = json.loads(z.read("person.json"))
        assert person["name_en"] == "Asha Patel" and person["aadhaar"] == "999988887777"
        assert len(json.loads(z.read("records/service_event.json"))) == 1
        assert "README.txt" in z.namelist()
    done = owner.post(f"{R}/{req['id']}/complete", json={"note": "Package handed over"}).json()
    assert done["status"] == "completed" and done["resolution_note"] == "Package handed over"
    assert owner.post(f"{R}/{req['id']}/refuse", json={"note": "too late now"}).status_code == 409
    actions = [a["action"] for a in owner.get("/api/v1/audit", params={"entity": "data_request"}).json()]
    for a in ("dpdp.request_received", "dpdp.request_started", "dpdp.access_export", "dpdp.request_completed"):
        assert a in actions
    # permissions: data.requests is owner/admin/headmaster only
    clerk = login_member(client, owner, "clerk")
    assert clerk.get(R).status_code == 403
    hm = login_member(client, owner, "headmaster")
    assert hm.get(R).json()["requests"][0]["id"] == req["id"]


def test_status_fields_change_only_through_the_dpdp_endpoints(owner):
    emp = _emp(owner)
    req = _request(owner, emp, "correction")
    assert owner.post(f"{R}/{req['id']}/complete", json={"note": "Corrected mobile"}).status_code == 409
    [res] = push(owner, change("data_request", req["id"], 1, {"status": "completed"}))
    assert res["status"] == "rejected" and res["error"]["code"] == "forbidden"
    [res] = push(
        owner,
        change(
            "data_request",
            uuid.uuid4(),
            0,
            {
                "subject_entity": "employee",
                "subject_id": emp,
                "request_type": "access",
                "received_on": "2026-01-01",
                "status": "completed",
            },
        ),
    )
    assert res["status"] == "rejected"
    refused = owner.post(f"{R}/{req['id']}/refuse", json={"note": "Identity not verified"}).json()
    assert refused["status"] == "refused" and refused["refusal_reason"] == "Identity not verified"


def test_erasure_keeps_retained_fields_and_needs_a_second_person(client, owner):
    emp = _emp(owner, aadhaar="999988887777", address="Station Road, Anand", date_of_birth="1970-05-31")
    _event(owner, emp)  # the service book must be retained
    owner.patch(f"{D}/employees/{emp}", json={"fields": {"mobile": "9000000001"}})
    req = _request(owner, emp, "erasure")
    assert owner.post(f"{R}/{req['id']}/erasure/propose").status_code == 409  # not started
    owner.post(f"{R}/{req['id']}/start")
    plan = owner.post(f"{R}/{req['id']}/erasure/propose").json()["erasure_plan"]
    erase = {e["field"] for e in plan["erase"]}
    assert {"mobile", "email", "aadhaar", "address"} <= erase
    assert not erase & {"name_en", "name_gu", "date_of_birth"}  # kept for the service book
    [svc_rule] = [r for r in plan["retained"] if r["entity"] == "service_event"]
    assert svc_rule["records"] == 1 and "VERIFY" in svc_rule["reference"]

    # the proposer cannot approve, even as owner
    r = owner.post(f"{R}/{req['id']}/erasure/approve", json={"note": "Approved by DPO"})
    assert r.status_code == 403
    admin = login_member(client, owner, "admin")
    done = admin.post(f"{R}/{req['id']}/erasure/approve", json={"note": "Approved by DPO"}).json()
    assert done["status"] == "completed" and done["erasure_approved_by"] == admin.user_id
    assert {"mobile", "email", "aadhaar", "address"} <= set(done["outcome"]["erased_fields"])

    e = owner.get(f"{D}/employees/{emp}").json()
    assert e["mobile"] is None and e["aadhaar"] is None and e["address"] is None
    assert e["name_en"] == "Asha Patel" and e["date_of_birth"] == "1970-05-31"
    # old values are gone from the revision history too
    history = json.dumps(owner.get(f"{D}/employees/{emp}/history").json())
    assert "9876543210" not in history and "9000000001" not in history and "Station Road" not in history
    audit = owner.get("/api/v1/audit", params={"entity": "employee", "record_id": emp}).json()
    executed = [a for a in audit if a["action"] == "dpdp.erasure_executed"]
    assert executed and "9876543210" not in json.dumps(executed)


def test_erasure_is_refused_with_the_retention_basis_when_nothing_can_go(client, owner):
    emp = _emp(owner, mobile=None, email=None)
    _event(owner, emp)
    req = _request(owner, emp, "erasure")
    owner.post(f"{R}/{req['id']}/start")
    out = owner.post(f"{R}/{req['id']}/erasure/propose").json()
    assert out["status"] == "refused"
    assert "Service book" in out["refusal_reason"] and "VERIFY" in out["refusal_reason"]


def test_erasure_without_retained_records_pseudonymises_the_name(client, owner):
    emp = _emp(owner)
    req = _request(owner, emp, "erasure")
    owner.post(f"{R}/{req['id']}/start")
    owner.post(f"{R}/{req['id']}/erasure/propose")
    hm = login_member(client, owner, "headmaster")
    assert hm.post(f"{R}/{req['id']}/erasure/approve", json={"note": "No records to keep"}).status_code == 200
    e = owner.get(f"{D}/employees/{emp}").json()
    assert e["name_en"].startswith("ERASED-") and e["name_gu"] == e["name_en"] and e["mobile"] is None


def test_student_gr_entry_is_retained(client, owner):
    school = owner.post(f"{D}/schools", json={"fields": {"name_en": "Shala"}}).json()["id"]
    r = owner.post(
        "/api/v1/school/students",
        json={
            "school_id": school,
            "gr_number": "101",
            "name_en": "Ravi Shah",
            "date_of_birth": "2014-03-25",
            "aadhaar": "123412341234",
            "mobile": "9000000002",
        },
    )
    assert r.status_code in (200, 201), r.text
    sid = r.json()["id"]
    req = _request(owner, sid, "erasure", subject="student")
    owner.post(f"{R}/{req['id']}/start")
    plan = owner.post(f"{R}/{req['id']}/erasure/propose").json()["erasure_plan"]
    assert {e["field"] for e in plan["erase"]} == {"aadhaar", "mobile"}
    assert plan["retained"][0]["entity"] == "student" and "General Register" in plan["retained"][0]["basis_en"]
