"""Server support for the browser (PWA) offline store: entity-filtered, masked pulls and
pushes, and the same validation for leave applications created offline."""

import uuid

from .conftest import login_member
from .test_leave import _emp, policy  # noqa: F401  (fixture)
from .test_sync import change, push

PULL = "/api/v1/sync/pull"


def test_pull_entity_filter_moves_cursor_past_other_entities(owner):
    emp = owner.post("/api/v1/data/employees", json={"fields": {"name_en": "Filtered"}}).json()
    owner.post("/api/v1/data/schools", json={"fields": {"name_en": "Shala"}})
    page = owner.get(PULL, params={"since": 0, "entities": "employee,student"}).json()
    assert {c["entity"] for c in page["changes"]} == {"employee"}
    assert [c["id"] for c in page["changes"]] == [emp["id"]]
    full = owner.get(PULL, params={"since": 0}).json()
    assert page["cursor"] == full["cursor"]  # hidden entity types do not stall the cursor
    r = owner.get(PULL, params={"since": 0, "entities": "employee,nope"})
    assert r.status_code == 422


def test_masked_pull_and_push_never_send_sensitive_values(owner):
    fields = {"name_en": "Masked", "aadhaar": "123412341234", "pan": "ABCDE1234F"}
    fields["bank_account_number"] = "001122334455"
    emp = owner.post("/api/v1/data/employees", json={"fields": fields}).json()
    assert emp["aadhaar"] == "123412341234"  # the owner may read sensitive values ...
    plain = owner.get(PULL, params={"since": 0, "entities": "employee"}).json()["changes"][0]["data"]
    assert plain["aadhaar"] == "123412341234"
    data = owner.get(PULL, params={"since": 0, "entities": "employee", "masked": True}).json()["changes"][0]["data"]
    # ... but a browser cache only ever receives masked values
    assert data["aadhaar"] == "••••••••1234" and data["pan"] == "••••••234F"
    assert data["bank_account_number"].endswith("4455") and data["bank_account_number"].startswith("••")
    assert data["name_en"] == "Masked"

    r = owner.post(
        "/api/v1/sync/push",
        json={"masked": True, "changes": [change("employee", emp["id"], emp["version"], {"designation": "Clerk"})]},
    )
    [res] = r.json()["results"]
    assert res["status"] == "applied" and res["record"]["aadhaar"] == "••••••••1234"
    assert res["record"]["designation"] == "Clerk"


def test_offline_leave_application_is_validated_like_the_api(client, owner, policy):  # noqa: F811
    emp = _emp(owner)
    clerk = login_member(client, owner, "clerk")
    owner.post(
        "/api/v1/leave/adjustments",
        json={
            "employee_id": emp,
            "leave_type": "el",
            "kind": "opening",
            "on_date": "2024-12-31",
            "days": 20,
            "reason": "Opening from leave account",
        },
    )

    def app(**kw):
        return change(
            "leave_application",
            uuid.uuid4(),
            0,
            {"employee_id": emp, "leave_type": "el", "from_date": "2025-04-01", "to_date": "2025-04-10", **kw},
        )

    [res] = push(clerk, app(days="40"))
    assert res["status"] == "rejected" and res["error"]["code"] == "invalid_days"  # more than the period
    [res] = push(clerk, app(to_date="2025-05-10", days="40"))
    assert res["status"] == "rejected" and res["error"]["code"] == "insufficient_balance"
    [res] = push(clerk, app())
    assert res["status"] == "rejected" and res["error"]["code"] == "invalid_days"  # days must be given offline
    [res] = push(clerk, app(leave_type="xyz", days="2"))
    assert res["status"] == "rejected" and res["error"]["code"] == "unknown_leave_type"
    [res] = push(clerk, app(days="10", reason="family function"))
    assert res["status"] == "applied" and res["record"]["status"] == "submitted"
    [res] = push(clerk, app(from_date="2025-04-05", to_date="2025-04-06", days="2"))
    assert res["status"] == "rejected" and res["error"]["code"] == "overlapping_leave"
    # an offline device cannot approve its own application
    [res] = push(clerk, app(from_date="2025-06-02", to_date="2025-06-03", days="2", status="approved"))
    assert res["status"] == "rejected" and res["error"]["code"] in ("forbidden", "permission_denied")
    apps = owner.get("/api/v1/leave/applications", params={"employee_id": emp}).json()
    assert [a["days"] for a in apps] == ["10"]


def test_offline_leave_application_needs_an_approved_policy(owner):
    emp = _emp(owner)
    [res] = push(
        owner,
        change(
            "leave_application",
            uuid.uuid4(),
            0,
            {"employee_id": emp, "leave_type": "el", "from_date": "2025-04-01", "to_date": "2025-04-02", "days": "2"},
        ),
    )
    assert res["status"] == "rejected" and res["error"]["code"] == "no_leave_policy"
