import uuid

import pytest
from sqlalchemy import select, text

from app.core.db import TenantScopeError, scoped_session
from app.core.security import totp
from app.models import Employee

from .conftest import PASSWORD, login_member, register

EMP = {
    "name_en": "Ramesh Patel",
    "name_gu": "રમેશભાઈ પટેલ",
    "date_of_birth": "1975-05-20",
    "appointment_date": "2001-06-15",
    "basic_pay": "45000.00",
    "designation": "Assistant Teacher",
    "aadhaar": "123412341234",
    "pan": "ABCDE1234F",
    "bank_account_number": "001122334455",
}


def create_employee(acc, **fields):
    r = acc.post("/api/v1/data/employees", json={"fields": {**EMP, **fields}})
    assert r.status_code == 201, r.text
    return r.json()


def test_register_login_me_refresh_logout(client):
    acc = register(client, email="clerk@example.com")
    r = client.post("/api/v1/auth/login", json={"email": "Clerk@Example.com", "password": PASSWORD})
    assert r.status_code == 200
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {r.json()['access_token']}"}).json()
    assert me["email"] == "clerk@example.com" and me["workspaces"][0]["role"] == "owner"
    # refresh token rotation: old refresh token cannot be reused
    r1 = client.post("/api/v1/auth/refresh", json={"refresh_token": acc.refresh_token})
    assert r1.status_code == 200
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": acc.refresh_token}).status_code == 401
    # logout revokes the session behind the access token
    new = r1.json()["access_token"]
    assert client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {new}"}).status_code == 204
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new}"}).status_code == 401


def test_weak_password_and_bad_login(client):
    r = client.post("/api/v1/auth/register", json={"email": "a@example.com", "password": "short", "full_name": "A"})
    assert r.status_code == 422
    register(client, email="b@example.com")
    assert (
        client.post("/api/v1/auth/login", json={"email": "b@example.com", "password": "Wrong-Pass123"}).status_code
        == 401
    )


def test_mfa_flow(client):
    acc = register(client, email="mfa@example.com")
    auth = {"Authorization": f"Bearer {acc.token}"}
    secret = client.post("/api/v1/auth/mfa/setup", headers=auth).json()["secret"]
    assert client.post("/api/v1/auth/mfa/enable", headers=auth, json={"code": "000000"}).status_code in (400, 200)
    client.post("/api/v1/auth/mfa/enable", headers=auth, json={"code": totp(secret)})
    r = client.post("/api/v1/auth/login", json={"email": "mfa@example.com", "password": PASSWORD})
    assert r.status_code == 401 and r.json()["detail"]["code"] == "mfa_required"
    r = client.post(
        "/api/v1/auth/login", json={"email": "mfa@example.com", "password": PASSWORD, "mfa_code": totp(secret)}
    )
    assert r.status_code == 200


def test_employee_crud_history_and_versions(owner):
    emp = create_employee(owner)
    assert emp["version"] == 1 and emp["aadhaar"] == "123412341234"  # owner may see sensitive
    r = owner.patch(
        f"/api/v1/data/employees/{emp['id']}", json={"fields": {"designation": "Head Teacher"}, "expected_version": 1}
    )
    assert r.status_code == 200 and r.json()["version"] == 2
    stale = owner.patch(
        f"/api/v1/data/employees/{emp['id']}", json={"fields": {"designation": "X"}, "expected_version": 1}
    )
    assert stale.status_code == 409
    hist = owner.get(f"/api/v1/data/employees/{emp['id']}/history").json()
    assert [h["version"] for h in hist] == [1, 2] and hist[1]["changed_fields"] == ["designation"]
    assert owner.get("/api/v1/data/employees", params={"q": "રમેશ"}).json()["total"] == 1
    assert owner.delete(f"/api/v1/data/employees/{emp['id']}").status_code == 204
    assert owner.get(f"/api/v1/data/employees/{emp['id']}").status_code == 404
    audit = owner.get("/api/v1/audit").json()
    assert {"employee.write", "employee.delete"} <= {a["action"] for a in audit}


def test_unknown_fields_and_bad_values_rejected(owner):
    r = owner.post("/api/v1/data/employees", json={"fields": {"name_en": "X", "is_admin": True}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "unknown_fields"
    r = owner.post("/api/v1/data/employees", json={"fields": {"name_en": "X", "date_of_birth": "31-31-2020"}})
    assert r.status_code == 400


def test_sensitive_fields_encrypted_at_rest_and_masked(client, app, owner):
    emp = create_employee(owner)
    with app.state.engine.connect() as conn:
        raw = conn.execute(text("SELECT aadhaar, pan FROM employees")).one()
    assert "1234" not in raw[0] and raw[0].startswith("gAAAA")  # Fernet token, not clear text
    viewer = login_member(client, owner, "viewer")
    seen = viewer.get(f"/api/v1/data/employees/{emp['id']}").json()
    assert seen["aadhaar"] == "••••••••1234" and seen["pan"] == "••••••234F"
    hist = viewer.get(f"/api/v1/data/employees/{emp['id']}/history").json()
    assert hist[0]["data"]["aadhaar"].startswith("••••")


def test_rbac(client, owner):
    emp = create_employee(owner)
    viewer = login_member(client, owner, "viewer")
    assert viewer.post("/api/v1/data/employees", json={"fields": {"name_en": "X"}}).status_code == 403
    clerk = login_member(client, owner, "data_entry")
    r = clerk.patch(f"/api/v1/data/employees/{emp['id']}", json={"fields": {"basic_pay": "99999"}})
    assert r.status_code == 403  # financial fields need employee.financial.write
    assert (
        clerk.patch(f"/api/v1/data/employees/{emp['id']}", json={"fields": {"mobile": "9876543210"}}).status_code == 200
    )
    assert viewer.get("/api/v1/members").status_code == 403


def test_school_scoped_membership(client, owner):
    s1 = owner.post("/api/v1/data/schools", json={"fields": {"name_en": "School One"}}).json()
    s2 = owner.post("/api/v1/data/schools", json={"fields": {"name_en": "School Two"}}).json()
    e1 = create_employee(owner, school_id=s1["id"], name_en="In One")
    e2 = create_employee(owner, school_id=s2["id"], name_en="In Two")
    hm = login_member(client, owner, "headmaster", school_ids=[s1["id"]])
    names = [e["name_en"] for e in hm.get("/api/v1/data/employees").json()["items"]]
    assert names == ["In One"]
    assert hm.get(f"/api/v1/data/employees/{e2['id']}").status_code == 404
    assert hm.patch(f"/api/v1/data/employees/{e1['id']}", json={"fields": {"school_id": s2["id"]}}).status_code == 403


def test_tenant_isolation_api(client):
    a = register(client, org="School A")
    b = register(client, org="School B")
    emp = create_employee(a)
    assert b.get(f"/api/v1/data/employees/{emp['id']}").status_code == 404
    assert b.get("/api/v1/data/employees").json()["total"] == 0
    assert b.patch(f"/api/v1/data/employees/{emp['id']}", json={"fields": {"name_en": "Hacked"}}).status_code == 404
    # B cannot claim A's workspace by sending its id
    hdr = {**b.headers, "X-Workspace-Id": a.workspace_id}
    assert client.get("/api/v1/data/employees", headers=hdr).status_code == 403


def test_tenant_isolation_at_orm_level(client, app):
    a = register(client, org="A")
    b = register(client, org="B")
    create_employee(a)
    f = app.state.sessionmaker
    with scoped_session(f, tenant_id=uuid.UUID(b.tenant_id), workspace_id=uuid.UUID(b.workspace_id)) as s:
        assert s.scalars(select(Employee)).all() == []
    with pytest.raises(TenantScopeError):
        with scoped_session(f) as s:
            s.scalars(select(Employee)).all()
    with pytest.raises(TenantScopeError):
        with scoped_session(f, tenant_id=uuid.UUID(b.tenant_id), workspace_id=uuid.UUID(b.workspace_id)) as s:
            s.add(Employee(tenant_id=uuid.UUID(a.tenant_id), workspace_id=uuid.UUID(a.workspace_id), name_en="X"))
            s.flush()


def test_plan_limit(client, app, owner):
    from app.models import Plan

    with app.state.sessionmaker() as s:
        s.info["bypass_tenant"] = True
        s.scalars(select(Plan).where(Plan.key == "trial")).one().limits = {"employees": 2}
        s.commit()
    create_employee(owner, employee_code="E1")
    create_employee(owner, employee_code="E2")
    r = owner.post("/api/v1/data/employees", json={"fields": {"name_en": "Third"}})
    assert r.status_code == 402 and r.json()["error"]["code"] == "plan_limit"


def test_service_book_and_approval(client, owner):
    emp = create_employee(owner)
    clerk = login_member(client, owner, "clerk")
    for etype, date in [("increment", "2010-07-01"), ("appointment", "2001-06-15"), ("promotion", "2015-01-01")]:
        r = clerk.post(
            "/api/v1/data/service-events",
            json={
                "fields": {
                    "employee_id": emp["id"],
                    "event_type": etype,
                    "effective_date": date,
                    "order_number": f"ORD/{etype}",
                    "entered_by": clerk.user_id,
                    "details": {"pay_after": "30000"},
                }
            },
        )
        assert r.status_code == 201, r.text
    book = owner.get(f"/api/v1/data/employees/{emp['id']}/service-book").json()
    assert [e["event_type"] for e in book["events"]] == ["appointment", "increment", "promotion"]
    ev_id = book["events"][0]["id"]
    assert clerk.post(f"/api/v1/data/service-events/{ev_id}/approve").status_code == 403  # clerk lacks approve
    hm = login_member(client, owner, "headmaster")
    r = hm.post(f"/api/v1/data/service-events/{ev_id}/approve")
    assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["approved_by"] == hm.user_id


def test_formula_endpoints(client, owner):
    fns = client.get("/api/v1/formulas/functions").json()
    assert any(f["name"] == "YEARS_BETWEEN" and f["description_gu"] for f in fns)
    r = client.post("/api/v1/formulas/validate", json={"expression": "basic * da_rate / 100 + FOO(1)"}).json()
    assert not r["valid"] and r["references"] == ["basic", "da_rate"]
    r = client.post(
        "/api/v1/formulas/evaluate",
        json={"expression": "ROUND(basic * da_rate / 100)", "values": {"basic": 45000, "da_rate": 58}},
    ).json()
    assert r == {"ok": True, "result": "26100", "type": "Decimal"}
    for frm, to, rate in [("2024-01-01", "2024-06-30", "50"), ("2024-07-01", None, "53")]:
        owner.post(
            "/api/v1/data/formula-definitions",
            json={
                "fields": {
                    "key": "da_rate",
                    "expression": rate,
                    "effective_from": frm,
                    "effective_to": to,
                    "reference": "GR/DA/2024",
                    "description_gu": "મોંઘવારી ભથ્થાનો દર",
                }
            },
        )
    eff = owner.get("/api/v1/formulas/effective/da_rate", params={"on": "2024-03-15"}).json()
    assert eff["expression"] == "50"
    assert owner.get("/api/v1/formulas/effective/da_rate", params={"on": "2025-01-01"}).json()["expression"] == "53"
    assert owner.get("/api/v1/formulas/effective/da_rate", params={"on": "2023-01-01"}).status_code == 404


def test_form_compute_with_master_and_save(owner):
    school = owner.post(
        "/api/v1/data/schools", json={"fields": {"name_en": "Shree School", "udise_code": "24070100101"}}
    ).json()
    emp = create_employee(owner, school_id=school["id"])
    definition = {
        "key": "pay_sheet",
        "title_en": "Pay sheet",
        "title_gu": "પગાર પત્રક",
        "entity": "employee",
        "fields": [
            {"key": "name", "type": "text", "label_en": "Name", "source": "employee.name_gu", "source_mode": "live"},
            {"key": "basic", "type": "currency", "label_en": "Basic", "source": "employee.basic_pay"},
            {"key": "da", "type": "formula", "label_en": "DA", "formula": "ROUND(PERCENT(basic, 58))"},
            {
                "key": "service_years",
                "type": "formula",
                "label_en": "Service",
                "formula": "YEARS_BETWEEN(employee.appointment_date, TODAY())",
            },
            {"key": "udise", "type": "formula", "label_en": "UDISE", "formula": 'LOOKUP("school", "udise_code")'},
            {
                "key": "aadhaar_last",
                "type": "formula",
                "label_en": "Aadhaar",
                "formula": 'LOOKUP("employee", "aadhaar")',
            },
        ],
    }
    analysis = owner.post("/api/v1/forms/analyze", json=definition).json()
    assert analysis["ok"], analysis
    fd = owner.post(
        "/api/v1/data/form-definitions",
        json={"fields": {"key": "pay_sheet", "title_en": "Pay sheet", "definition": definition, "status": "published"}},
    ).json()
    r = owner.post(
        f"/api/v1/forms/{fd['id']}/compute", json={"employee_id": emp["id"], "as_of": "2026-12-07", "save": True}
    ).json()
    assert r["values"]["name"] == "રમેશભાઈ પટેલ"
    assert r["values"]["da"] == "26100" and r["values"]["service_years"] == "25"
    assert r["values"]["udise"] == "24070100101" and r["values"]["aadhaar_last"] == "123412341234"
    assert r["submission_id"] and "verified" in r["notice"]
    sub = owner.get(f"/api/v1/data/form-submissions/{r['submission_id']}").json()
    assert sub["computed"]["da"] == "26100" and sub["calculation_trace"]


def test_platform_admin_is_separate(client, app, owner):
    assert client.get("/api/v1/platform/tenants", headers={"Authorization": f"Bearer {owner.token}"}).status_code == 403
    from app.models import User

    with app.state.sessionmaker() as s:
        s.info["bypass_tenant"] = True
        s.get(User, uuid.UUID(owner.user_id)).is_platform_admin = True
        s.commit()
    auth = {"Authorization": f"Bearer {owner.token}"}
    plans = client.get("/api/v1/platform/plans", headers=auth).json()
    assert {"trial", "single_school", "enterprise"} <= {p["key"] for p in plans}
    r = client.post(
        f"/api/v1/platform/tenants/{owner.tenant_id}/status",
        headers=auth,
        json={"status": "suspended", "reason": "non-payment"},
    )
    assert r.status_code == 200
    assert owner.get("/api/v1/data/employees").status_code == 403


def test_isolation_applies_inside_subqueries(client, app):
    from sqlalchemy import func

    a = register(client, org="A")
    b = register(client, org="B")
    create_employee(a)
    with scoped_session(
        app.state.sessionmaker, tenant_id=uuid.UUID(b.tenant_id), workspace_id=uuid.UUID(b.workspace_id)
    ) as s:
        sub = select(Employee).subquery()
        assert s.scalar(select(func.count()).select_from(sub)) == 0
        assert s.scalar(select(func.count(Employee.id))) == 0


def test_form_preview_unsaved_definition(owner):
    emp = create_employee(owner)
    definition = {
        "key": "draft",
        "title_en": "Draft",
        "fields": [
            {"key": "basic", "type": "currency", "label_en": "Basic", "source": "employee.basic_pay"},
            {"key": "da", "type": "formula", "label_en": "DA", "formula": "ROUND(PERCENT(basic, rate))"},
            {"key": "rate", "type": "percentage", "label_en": "Rate"},
        ],
    }
    r = owner.post(
        "/api/v1/forms/preview", json={"definition": definition, "values": {"rate": 50}, "employee_id": emp["id"]}
    ).json()
    assert r["values"]["da"] == "22500" and r["analysis"]["evaluation_order"] == ["da"]
    bad = {**definition, "fields": [{"key": "x", "type": "formula", "label_en": "X", "formula": "x + 1"}]}
    r = owner.post("/api/v1/forms/preview", json={"definition": bad}).json()
    assert not r["ok"] and r["analysis"]["errors"][0]["code"] == "circular_reference"
