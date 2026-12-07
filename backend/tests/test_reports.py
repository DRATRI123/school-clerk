"""Report builder: isolation, scoping, permissions, masking, Decimal totals, groups, exports, saved reports."""

import datetime as dt
import io
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from app.reports.query import relative_range

from .conftest import login_member, register

R = "/api/v1/reports"
D = "/api/v1/data"


def _school(acc, name, gu=None):
    r = acc.post(f"{D}/schools", json={"fields": {"name_en": name, "name_gu": gu}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _emp(acc, name, school_id=None, **kw):
    r = acc.post(f"{D}/employees", json={"fields": {"name_en": name, "school_id": school_id, **kw}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.fixture
def data(owner):
    s1 = _school(owner, "Alpha School", "આલ્ફા શાળા")
    s2 = _school(owner, "Beta School", "બીટા શાળા")
    e1 = _emp(owner, "Asha", s1, name_gu="આશા", basic_pay="10000.10", aadhaar="123412341234", designation="Teacher")
    e2 = _emp(owner, "Bhavin", s1, name_gu="ભાવિન", basic_pay="20000.20", designation="Teacher")
    e3 = _emp(owner, "Chetan", s2, name_gu="ચેતન", basic_pay="0.30", designation="Clerk")
    _emp(owner, "Deleted", s2, basic_pay="99999")
    gone = owner.get(f"{D}/employees", params={"q": "Deleted"}).json()["items"][0]["id"]
    assert owner.delete(f"{D}/employees/{gone}").status_code == 204
    return {"s1": s1, "s2": s2, "e1": e1, "e2": e2, "e3": e3}


def run(acc, query, **kw):
    return acc.post(f"{R}/run", json={"query": query, **kw})


def names(res):
    return sorted(r["name_en"] for r in res.json()["rows"])


def test_tenant_isolation_including_joined_records(client, owner, data):
    other = register(client, org="Other Trust")
    _emp(other, "Zara")
    r = run(other, {"entity": "employee", "columns": [{"field": "name_en"}]})
    assert r.status_code == 200 and names(r) == ["Zara"]
    # a record in another tenant pointing at our employee's id never reveals that employee
    ev = other.post(
        f"{D}/service-events",
        json={"fields": {"employee_id": data["e1"], "event_type": "increment", "effective_date": "2025-07-01"}},
    )
    assert ev.status_code == 201, ev.text
    r = run(other, {"entity": "service_event", "columns": [{"field": "event_type"}, {"field": "employee.name_en"}]})
    assert r.status_code == 200
    assert r.json()["rows"] == [{"event_type": "increment", "employee.name_en": None}]
    # soft-deleted rows are excluded for the owner
    assert names(run(owner, {"entity": "employee", "columns": [{"field": "name_en"}]})) == ["Asha", "Bhavin", "Chetan"]


def test_school_scoping(client, owner, data):
    for e in ("e1", "e3"):
        owner.post(
            f"{D}/service-events",
            json={"fields": {"employee_id": data[e], "event_type": "increment", "effective_date": "2025-07-01"}},
        )
    scoped = login_member(client, owner, "clerk", school_ids=[data["s1"]])
    r = run(scoped, {"entity": "employee", "columns": [{"field": "name_en"}]})
    assert names(r) == ["Asha", "Bhavin"]
    r = run(scoped, {"entity": "service_event", "columns": [{"field": "employee.name_en"}]})
    assert [x["employee.name_en"] for x in r.json()["rows"]] == ["Asha"]
    r = run(scoped, {"entity": "school", "columns": [{"field": "name_en"}]})
    assert names(r) == ["Alpha School"]
    s = scoped.get(f"{R}/search", params={"q": "ચેતન"}).json()["results"]
    assert s == []
    assert owner.get(f"{R}/search", params={"q": "ચેતન"}).json()["results"][0]["title_en"] == "Chetan"


def test_permissions(client, owner, data):
    viewer = login_member(client, owner, "viewer")  # no leave.read
    r = run(viewer, {"entity": "leave_application", "columns": [{"field": "leave_type"}]})
    assert r.status_code == 403
    teacher = login_member(client, owner, "teacher")  # no report.read
    assert teacher.get(f"{R}/meta").status_code == 403
    assert run(teacher, {"entity": "school", "columns": [{"field": "name_en"}]}).status_code == 403
    meta = viewer.get(f"{R}/meta").json()
    assert "leave_application" not in {e["entity"] for e in meta["entities"]} and not meta["can_design"]
    saved = viewer.post(
        f"{R}/saved", json={"name_en": "x", "definition": {"entity": "school", "columns": [{"field": "name_en"}]}}
    )
    assert saved.status_code == 403


def test_sensitive_fields_masked_and_not_filterable(client, owner, data):
    q = {"entity": "employee", "columns": [{"field": "name_en"}, {"field": "aadhaar"}], "sort": [{"field": "name_en"}]}
    assert run(owner, q).json()["rows"][0]["aadhaar"] == "123412341234"
    viewer = login_member(client, owner, "viewer")
    res = run(viewer, q).json()
    assert res["rows"][0]["aadhaar"] == "••••••••1234" and res["columns"][1]["masked"]
    bad = run(owner, {**q, "filters": [{"field": "aadhaar", "op": "eq", "value": "123412341234"}]})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid_field"
    assert run(owner, {**q, "group_by": ["aadhaar"]}).status_code == 400


def test_aggregates_are_exact_decimal(owner, data):
    r = run(
        owner,
        {
            "entity": "employee",
            "columns": [{"field": "name_en"}],
            "aggregates": [
                {"fn": "count"},
                {"fn": "sum", "field": "basic_pay"},
                {"fn": "avg", "field": "basic_pay"},
                {"fn": "min", "field": "basic_pay"},
                {"fn": "max", "field": "basic_pay"},
            ],
        },
    ).json()
    t = r["grand_total"]
    assert t["count"] == 3
    assert Decimal(t["sum__basic_pay"]) == Decimal("30000.60")
    assert t["avg__basic_pay"] == "10000.20"
    assert Decimal(t["min__basic_pay"]) == Decimal("0.30") and Decimal(t["max__basic_pay"]) == Decimal("20000.20")
    assert run(owner, {"entity": "employee", "aggregates": [{"fn": "sum", "field": "name_en"}]}).status_code == 400


def test_group_subtotals_and_chart(owner, data):
    q = {
        "entity": "employee",
        "columns": [{"field": "name_en"}, {"field": "basic_pay"}],
        "group_by": ["school.name_en"],
        "aggregates": [{"fn": "count"}, {"fn": "sum", "field": "basic_pay"}],
        "sort": [{"field": "sum__basic_pay", "direction": "desc"}],
        "chart": {"type": "pie"},
    }
    res = run(owner, q).json()
    g = res["groups"]
    assert [x["label"] for x in g] == ["Alpha School", "Beta School"]
    assert g[0]["count"] == 2 and Decimal(g[0]["aggregates"]["sum__basic_pay"]) == Decimal("30000.30")
    assert [r["name_en"] for r in g[0]["rows"]] == ["Asha", "Bhavin"]
    assert Decimal(res["grand_total"]["sum__basic_pay"]) == Decimal("30000.60")
    assert res["chart"]["type"] == "pie" and len(res["chart"]["series"]) == 1
    assert res["chart"]["labels"] == ["Alpha School", "Beta School"]
    assert res["group_columns"][0]["label_gu"].startswith("શાળા")
    # sorting by a detail field orders the rows inside each group
    res = run(owner, {**q, "sort": [{"field": "name_en", "direction": "desc"}]}).json()
    assert [x["label"] for x in res["groups"]] == ["Alpha School", "Beta School"]
    assert [r["name_en"] for r in res["groups"][0]["rows"]] == ["Bhavin", "Asha"]


def test_invalid_fields_rejected(owner, data):
    for field in ("tenant_id", "password_hash", "employee.school.tenant_id", "custom", "school.nope", "x.y.z.w"):
        r = run(owner, {"entity": "service_event", "columns": [{"field": field}]})
        assert r.status_code in (400, 422), (field, r.text)
    assert run(owner, {"entity": "report_definition", "columns": [{"field": "name_en"}]}).status_code == 400
    assert run(owner, {"entity": "employee", "columns": [{"field": "name_en"}], "sql": "1"}).status_code == 422
    r = run(owner, {"entity": "employee", "columns": [{"field": "name_en; drop table employees"}]})
    assert r.status_code == 422
    r = run(
        owner,
        {
            "entity": "employee",
            "columns": [{"field": "name_en"}],
            "filters": [{"field": "basic_pay", "op": "gt", "value": "abc"}],
        },
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_value"


def test_filters_params_and_relative_dates(owner, data):
    for e, d in (("e1", "2025-02-10"), ("e2", "2025-06-01"), ("e3", "2024-12-31")):
        owner.patch(f"{D}/employees/{data[e]}", json={"fields": {"retirement_date": d}})
    base = {"entity": "employee", "columns": [{"field": "name_en"}]}
    f = [{"field": "retirement_date", "op": "relative", "value": "this_year"}]
    assert names(run(owner, {**base, "filters": f}, as_of="2025-03-15")) == ["Asha", "Bhavin"]
    f = [{"field": "retirement_date", "op": "relative", "value": "last_fy"}]
    assert names(run(owner, {**base, "filters": f}, as_of="2025-05-01")) == ["Asha", "Chetan"]
    f = [{"field": "retirement_date", "op": "between", "param": "range"}]
    assert run(owner, {**base, "filters": f}).json()["error"]["code"] == "missing_parameter"
    r = run(owner, {**base, "filters": f}, params={"range": ["2025-01-01", "2025-03-01"]})
    assert names(r) == ["Asha"]
    f = [
        {"field": "name_gu", "op": "contains", "value": "ભા"},
        {"field": "designation", "op": "eq", "value": "Clerk"},
    ]
    assert names(run(owner, {**base, "filters": f, "match": "any"})) == ["Bhavin", "Chetan"]
    f = [{"field": "school.name_en", "op": "in", "value": ["Beta School"]}]
    assert names(run(owner, {**base, "filters": f})) == ["Chetan"]
    f = [{"field": "mobile", "op": "is_empty"}, {"field": "basic_pay", "op": "gte", "value": 10000.1}]
    assert names(run(owner, {**base, "filters": f})) == ["Asha", "Bhavin"]
    assert relative_range("this_fy", dt.date(2025, 2, 1)) == (dt.date(2024, 4, 1), dt.date(2025, 3, 31))
    assert relative_range("last_month", dt.date(2025, 1, 15)) == (dt.date(2024, 12, 1), dt.date(2024, 12, 31))


def test_xlsx_and_html_export(owner, data):
    q = {
        "entity": "employee",
        "columns": [{"field": "name_gu"}, {"field": "basic_pay"}],
        "group_by": ["school.name_en"],
        "aggregates": [{"fn": "sum", "field": "basic_pay"}],
    }
    r = owner.post(f"{R}/export", json={"query": q, "format": "xlsx", "lang": "gu", "title": "પગાર અહેવાલ"})
    assert r.status_code == 200, r.text
    ws = load_workbook(io.BytesIO(r.content)).active
    assert ws["A1"].value == "પગાર અહેવાલ"
    headers = [c.value for c in ws[3]]
    assert headers[:3] == ["શાળા: શાળાનું નામ (અંગ્રેજી)", "નામ (ગુજરાતી)", "મૂળ પગાર"]
    values = [[c.value for c in row] for row in ws.iter_rows(min_row=4)]
    assert values[0][:2] == ["Alpha School", "આશા"] and str(values[0][2]) == "10000.1"
    assert values[2][1].startswith("પેટા કુલ") and str(values[2][3]) == "30000.3"
    assert values[-1][0].startswith("કુલ સરવાળો") and str(values[-1][3]) == "30000.6"
    assert ws.cell(row=4, column=3).number_format.startswith("[>=10000000]")  # Indian grouping
    h = owner.post(f"{R}/export", json={"query": q, "format": "html", "lang": "gu"})
    assert h.status_code == 200 and "મૂળ પગાર" in h.text and "30,000.30" in h.text


def test_saved_reports_owner_and_sharing(client, owner, data):
    clerk = login_member(client, owner, "clerk")
    viewer = login_member(client, owner, "viewer")
    definition = {
        "entity": "employee",
        "columns": [{"field": "name_en"}],
        "filters": [{"field": "designation", "op": "eq", "param": "designation", "value": "Teacher"}],
    }
    private = clerk.post(f"{R}/saved", json={"name_en": "Mine", "definition": definition})
    assert private.status_code == 201, private.text
    shared = clerk.post(
        f"{R}/saved", json={"name_en": "Teachers", "name_gu": "શિક્ષકો", "shared": True, "definition": definition}
    )
    sid = shared.json()["id"]
    assert shared.json()["owner_id"] == clerk.user_id
    assert [x["name_en"] for x in viewer.get(f"{R}/saved").json()] == ["Teachers"]
    assert viewer.get(f"{R}/saved/{private.json()['id']}").status_code == 404
    r = viewer.post(f"{R}/run", json={"report_id": sid})
    assert names(r) == ["Asha", "Bhavin"] and r.json()["report"]["name_gu"] == "શિક્ષકો"
    r = viewer.post(f"{R}/run", json={"report_id": sid, "params": {"designation": "Clerk"}})
    assert names(r) == ["Chetan"]
    other_designer = login_member(client, owner, "accountant")
    assert other_designer.patch(f"{R}/saved/{sid}", json={"name_en": "Hijack"}).status_code == 403
    bad = clerk.patch(f"{R}/saved/{sid}", json={"definition": {"entity": "employee", "columns": [{"field": "nope"}]}})
    assert bad.status_code == 400
    ok = clerk.patch(f"{R}/saved/{sid}", json={"shared": False})
    assert ok.status_code == 200 and viewer.get(f"{R}/saved").json() == []
    assert clerk.delete(f"{R}/saved/{sid}").status_code == 204
    assert [x["name_en"] for x in clerk.get(f"{R}/saved").json()] == ["Mine"]
    hits = clerk.get(f"{R}/search", params={"q": "Mine"}).json()["results"]
    assert [h["entity"] for h in hits] == ["report_definition"]
