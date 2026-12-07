"""Leave policy, ledger, applications, approval, service-book posting, register, pension link."""

import datetime as dt
import json
from decimal import Decimal
from pathlib import Path

import pytest

from app.leave.ledger import Txn, balance, count_days, ledger
from app.leave.policy import PolicyDefinition

from .conftest import login_member
from .test_sync import change, push

SAMPLE = json.loads((Path(__file__).parent.parent / "app/leave/packs/gujarat_leave_sample.json").read_text("utf-8"))
L = "/api/v1/leave"


def pol() -> PolicyDefinition:
    return PolicyDefinition.model_validate(SAMPLE["definition"])


# ------------------------------------------------------------------ ledger
def test_el_credits_prorata_reduction_and_cap():
    p = pol()
    rows = ledger(
        p,
        "el",
        service_start=dt.date(2024, 3, 10),
        as_of=dt.date(2025, 8, 1),
        txns=[Txn(dt.date(2025, 2, 3), "debit", Decimal(5))],
        reducing_leave=[(dt.date(2025, 3, 1), dt.date(2025, 3, 20), Decimal(20))],
    )
    assert [(r["kind"], r["days"]) for r in rows] == [
        ("credit", "8"),  # 3 completed months to 1 July × 15/6 = 7.5 → 8
        ("credit", "15"),
        ("credit", "15"),
        ("debit", "-5"),
        ("credit", "13"),  # reduced by 1/10 of 20 days EOL
    ]
    assert balance(rows) == 46
    long = ledger(p, "el", service_start=dt.date(1990, 1, 1), as_of=dt.date(2025, 1, 1), txns=[])
    assert balance(long) == 300 and "capped" in long[-1]["note"]


def test_opening_resets_and_cl_lapses():
    p = pol()
    rows = ledger(
        p,
        "el",
        service_start=dt.date(2000, 1, 1),
        as_of=dt.date(2025, 3, 1),
        txns=[Txn(dt.date(2024, 12, 31), "opening", Decimal(120), "from register")],
    )
    assert balance(rows) == 135  # 120 opening + 15 on 1 Jan 2025
    cl = ledger(p, "cl", service_start=dt.date(2023, 1, 1), as_of=dt.date(2025, 2, 1), txns=[])
    assert balance(cl) == 12 and [r["kind"] for r in cl].count("lapse") == 2


def test_count_days_and_policy_validation():
    p = pol()
    assert count_days(p.type("el"), dt.date(2025, 6, 2), dt.date(2025, 6, 8)) == 7
    assert count_days(p.type("cl"), dt.date(2025, 6, 2), dt.date(2025, 6, 8)) == 6  # Sunday 8 June excluded
    bad = json.loads(json.dumps(SAMPLE["definition"]))
    bad["types"][2]["debit_from"] = "eol"  # eol keeps no balance
    with pytest.raises(ValueError):
        PolicyDefinition.model_validate(bad)


# --------------------------------------------------------------------- API
@pytest.fixture
def policy(owner):
    p = owner.post(f"{L}/policies/import-sample")
    assert p.status_code == 201, p.text
    r = owner.post(f"{L}/policies/{p.json()['id']}/approve", json={"note": "Checked against GCS Leave Rules"})
    assert r.status_code == 200, r.text  # an owner may approve their own edit (recorded in audit)
    return r.json()


def _emp(owner, joining="2010-06-01", **kw):
    r = owner.post(
        "/api/v1/data/employees",
        json={
            "fields": {
                "name_en": "Asha",
                "name_gu": "આશા",
                "joining_date": joining,
                "date_of_birth": "1975-05-20",
                **kw,
            }
        },
    )
    return r.json()["id"]


def test_no_policy_and_policy_approval_rules(client, owner):
    emp = _emp(owner)
    r = owner.get(f"{L}/employees/{emp}")
    assert r.status_code == 400 and r.json()["error"]["code"] == "no_leave_policy"
    p = owner.post(f"{L}/policies/import-sample").json()
    hm = login_member(client, owner, "headmaster")
    hm.patch(f"{L}/policies/{p['id']}", json={"name_en": "Edited"})
    assert hm.post(f"{L}/policies/{p['id']}/approve", json={"note": "self approval"}).status_code == 403
    clerk = login_member(client, owner, "clerk")
    assert clerk.post(f"{L}/policies/{p['id']}/approve", json={"note": "not allowed"}).status_code == 403
    assert owner.post(f"{L}/policies/{p['id']}/approve", json={"note": "checked"}).status_code == 200
    assert owner.patch(f"{L}/policies/{p['id']}", json={"name_en": "x"}).json()["error"]["code"] == "locked"
    assert owner.post(f"{L}/policies/{p['id']}/new-version").json()["policy_version"] == 2


def test_apply_approve_posts_to_service_book_and_cancel(client, owner, policy):
    emp = _emp(owner)
    clerk = login_member(client, owner, "clerk")
    r = clerk.post(
        f"{L}/adjustments",
        json={
            "employee_id": emp,
            "leave_type": "el",
            "kind": "opening",
            "on_date": "2024-12-31",
            "days": 20,
            "reason": "Opening from leave account",
        },
    )
    assert r.status_code == 201, r.text
    # balance 20 + 15 (1 Jan 2025) = 35; 40 days is too many
    r = clerk.post(
        f"{L}/applications",
        json={"employee_id": emp, "leave_type": "el", "from_date": "2025-04-01", "to_date": "2025-05-10"},
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "insufficient_balance"
    assert r.json()["error"]["details"]["available"] == "35"
    r = clerk.post(
        f"{L}/applications",
        json={
            "employee_id": emp,
            "leave_type": "el",
            "from_date": "2025-04-01",
            "to_date": "2025-04-10",
            "reason": "Family",
        },
    )
    assert r.status_code == 201 and r.json()["days"] == "10" and r.json()["status"] == "submitted"
    app_id = r.json()["id"]
    r = clerk.post(
        f"{L}/applications",
        json={"employee_id": emp, "leave_type": "cl", "from_date": "2025-04-05", "to_date": "2025-04-05"},
    )
    assert r.json()["error"]["code"] == "overlapping_leave"
    assert clerk.post(f"{L}/applications/{app_id}/approve", json={}).status_code == 403  # clerk cannot approve

    hm = login_member(client, owner, "headmaster")
    r = hm.post(f"{L}/applications/{app_id}/approve", json={"order_number": "RJA/12/2025"})
    assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["service_event_id"]
    ev = owner.get(f"/api/v1/data/service-events/{r.json()['service_event_id']}").json()
    assert ev["event_type"] == "leave" and ev["status"] == "approved" and ev["details"]["leave_type"] == "el"
    assert ev["order_number"] == "RJA/12/2025"
    data = owner.get(f"{L}/employees/{emp}", params={"as_of": "2025-06-01"}).json()
    el = next(t for t in data["types"] if t["key"] == "el")
    assert el["balance"] == "25"
    # approved leave is frozen
    assert clerk.patch(f"/api/v1/data/employees/{emp}", json={"fields": {"mobile": "1"}}).status_code == 200
    [res] = push(clerk, change("leave_application", app_id, r.json()["version"], {"days": "1"}))
    assert res["status"] == "rejected" and res["error"]["code"] == "locked"
    # cancel restores the balance and marks the service-book entry
    r = hm.post(f"{L}/applications/{app_id}/cancel", json={"note": "Joined early"})
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert owner.get(f"/api/v1/data/service-events/{ev['id']}").json()["status"] == "cancelled"
    data = owner.get(f"{L}/employees/{emp}", params={"as_of": "2025-06-01"}).json()
    assert next(t for t in data["types"] if t["key"] == "el")["balance"] == "35"


def test_commuted_debits_double_hpl_and_cl_not_in_service_book(owner, policy):
    emp = _emp(owner, joining="2024-01-01")
    r = owner.post(
        f"{L}/applications",
        json={"employee_id": emp, "leave_type": "commuted", "from_date": "2025-02-03", "to_date": "2025-02-07"},
    )
    assert r.status_code == 201
    owner.post(f"{L}/applications/{r.json()['id']}/approve", json={})
    r = owner.post(
        f"{L}/applications",
        json={"employee_id": emp, "leave_type": "cl", "from_date": "2025-03-03", "to_date": "2025-03-03", "days": 0.5},
    )
    assert r.status_code == 201 and r.json()["days"] == "0.5"
    r = owner.post(f"{L}/applications/{r.json()['id']}/approve", json={})
    assert r.json()["service_event_id"] is None
    data = owner.get(f"{L}/employees/{emp}", params={"as_of": "2025-03-31"}).json()
    bal = {t["key"]: t.get("balance") for t in data["types"]}
    assert bal["hpl"] == "20"  # 10 + 10 + 10 − 2×5
    assert bal["cl"] == "11.5"
    r = owner.post(
        f"{L}/applications",
        json={"employee_id": emp, "leave_type": "el", "from_date": "2025-03-10", "to_date": "2025-03-10", "days": 0.5},
    )
    assert r.json()["error"]["code"] == "invalid_days"  # EL is not taken in half days
    r = owner.post(
        f"{L}/applications",
        json={"employee_id": emp, "leave_type": "maternity", "from_date": "2025-04-01", "to_date": "2025-12-31"},
    )
    assert r.json()["error"]["code"] == "too_many_days"


def test_eol_is_non_qualifying_for_pension_and_el_feeds_encashment(client, owner, policy):
    emp = _emp(
        owner,
        joining="1995-07-01",
        appointment_date="1995-07-01",
        date_of_birth="1968-03-14",
        basic_pay="56100",
        pension_scheme="OPS",
    )
    owner.post(
        "/api/v1/data/service-events",
        json={
            "fields": {
                "employee_id": emp,
                "event_type": "appointment",
                "effective_date": "1995-07-01",
                "status": "approved",
            }
        },
    )
    owner.post(
        f"{L}/adjustments",
        json={
            "employee_id": emp,
            "leave_type": "el",
            "kind": "opening",
            "on_date": "2020-12-31",
            "days": 200,
            "reason": "Opening",
        },
    )
    r = owner.post(
        f"{L}/applications",
        json={"employee_id": emp, "leave_type": "eol", "from_date": "2001-01-01", "to_date": "2001-03-31"},
    )
    owner.post(f"{L}/applications/{r.json()['id']}/approve", json={})

    pack = owner.post("/api/v1/pension/packs/import-sample").json()
    hm = login_member(client, owner, "headmaster")
    hm.post(f"/api/v1/pension/packs/{pack['id']}/approve", json={"note": "checked"})
    case = owner.post("/api/v1/pension/cases", json={"employee_id": emp, "inputs": {"da_percent": "58"}}).json()
    v = case["result"]["values"]
    assert v["non_qualifying_days"] == "90"  # the approved EOL, posted to the service book
    assert v["qualifying_years"] == "30.5"
    el_today = next(t for t in owner.get(f"{L}/employees/{emp}").json()["types"] if t["key"] == "el")["balance"]
    assert v["earned_leave_days"] == el_today and Decimal(el_today) >= 200


def test_register(owner, policy):
    emp = _emp(owner, joining="2023-01-01")
    r = owner.post(
        f"{L}/applications",
        json={"employee_id": emp, "leave_type": "el", "from_date": "2024-05-06", "to_date": "2024-05-10"},
    )
    owner.post(f"{L}/applications/{r.json()['id']}/approve", json={})
    reg = owner.get(f"{L}/register", params={"year": 2024}).json()
    row = next(x for x in reg["rows"] if x["employee_id"] == emp)
    el = row["balances"]["el"]
    assert el == {"opening": "30", "credited": "30", "availed": "5", "lapsed": "0", "adjusted": "0", "closing": "55"}
    assert row["balances"]["cl"]["lapsed"] == "12" and row["balances"]["cl"]["closing"] == "12"
    viewer = login_member(owner.client, owner, "viewer")
    assert viewer.get(f"{L}/register", params={"year": 2024}).status_code == 403
