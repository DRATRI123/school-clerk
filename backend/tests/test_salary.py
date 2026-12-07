"""Salary: pack approval, bill calculation, rounding, runs with check/lock, overrides,
increments, arrears, reports and tenant isolation."""

import copy
import io
import json
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook

from app.salary.engine import compute_bill, pay_context, propose_increment, run_context
from app.salary.pack import SalaryPackDefinition

from .conftest import login_member, register
from .test_sync import change, push

SAMPLE = json.loads((Path(__file__).parent.parent / "app/salary/packs/gujarat_salary_sample.json").read_text("utf-8"))
S = "/api/v1/salary"


def pack(**params) -> SalaryPackDefinition:
    d = copy.deepcopy(SAMPLE["definition"])
    for p in d["parameters"]:
        if p["key"] in params:
            p["value"] = params[p["key"]]
    return SalaryPackDefinition.model_validate(d)


def master(p, emp, year=2025, month=7, city="Y", lwp=0):
    return {
        "employee": emp,
        "pay": pay_context(p, emp),
        "run": run_context(year, month, city),
        "leave": {"lwp_days": Decimal(lwp)},
    }


NPS_EMP = {"basic_pay": "56100.00", "pay_level": "10", "pension_scheme": "NPS"}


# ------------------------------------------------------------------ engine
def test_hand_verified_bill():
    """Level 10, basic ₹56,100, NPS, Y-class city, July 2025 (31 days), 2 days without pay,
    TDS ₹5,000 entered; sample pack: DA 55%, HRA(Y) 20%, medical ₹1,000, TA ₹3,600 (level ≥ 9),
    PT ₹200 (gross ≥ ₹12,000), GIS ₹400.

        paid days      31 − 2                              = 29
        basic          56,100 × 29 / 31 = 52,480.645…      → 52,481 (nearest rupee)
        DA             52,481 × 55%      = 28,864.55       → 28,865
        HRA            52,481 × 20%      = 10,496.20       → 10,496
        medical                                            =  1,000
        transport                                          =  3,600
        gross          52,481 + 28,865 + 10,496 + 1,000 + 3,600 = 96,442
        NPS (10%)      (52,481 + 28,865) × 10% = 8,134.60  →  8,135 (rounded up)
        GPF/CPF        not on these schemes                =      0
        PT             gross ≥ 12,000                      =    200
        GIS                                                =    400
        income tax     entered                             =  5,000
        deductions     8,135 + 200 + 400 + 5,000           = 13,735
        net            96,442 − 13,735                     = 82,707
        NPS employer   81,346 × 14% = 11,388.44            → 11,389 (rounded up, not in net)
    """
    p = pack()
    r = compute_bill(p, master(p, NPS_EMP, lwp=2), {"income_tax": "5000"})
    assert r.ok, r.errors
    assert r.heads == {
        "basic": "52481",
        "da": "28865",
        "hra": "10496",
        "medical": "1000",
        "transport": "3600",
        "arrears": "0",
        "nps": "8135",
        "gpf": "0",
        "cpf": "0",
        "pt": "200",
        "gis": "400",
        "income_tax": "5000",
        "other_deduction": "0",
        "nps_employer": "11389",
    }
    assert r.totals == {"gross": "96442", "total_deductions": "13735", "net": "82707", "employer_total": "11389"}
    # GPF member: minimum subscription 6% of basic by default, or the amount entered
    gpf = {"basic_pay": "35400", "pay_level": "6", "pension_scheme": "GPF"}
    r = compute_bill(p, master(p, gpf, city="Z"), {})
    assert r.heads["gpf"] == "2124" and r.heads["nps"] == "0" and r.heads["transport"] == "1800"
    assert compute_bill(p, master(p, gpf, city="Z"), {"gpf": "5000"}).heads["gpf"] == "5000"


def test_rounding_policies_per_head():
    d = {
        "parameters": [{"key": "amt", "type": "decimal", "value": "1234.45", "label_en": "a"}],
        "heads": [
            {"key": "nearest", "kind": "earning", "formula": "amt", "label_en": "n"},
            {
                "key": "ten",
                "kind": "earning",
                "formula": "amt",
                "rounding": {"mode": "nearest", "to": 10},
                "label_en": "t",
            },
            {"key": "up", "kind": "earning", "formula": "amt", "rounding": {"mode": "up", "to": 1}, "label_en": "u"},
            {
                "key": "down10",
                "kind": "earning",
                "formula": "amt",
                "rounding": {"mode": "down", "to": 10},
                "label_en": "d",
            },
            {"key": "exact", "kind": "deduction", "formula": "amt", "rounding": {"mode": "none"}, "label_en": "e"},
        ],
    }
    p = SalaryPackDefinition.model_validate(d)
    r = compute_bill(p, {"pay": {}, "run": {}, "leave": {}}, {})
    assert r.heads == {"nearest": "1234", "ten": "1230", "up": "1235", "down10": "1230", "exact": "1234.45"}
    assert r.totals["gross"] == "4929" and r.totals["net"] == "3694.55"
    with pytest.raises(ValueError):  # reserved total key
        SalaryPackDefinition.model_validate(
            {"heads": [{"key": "net", "kind": "earning", "formula": "1", "label_en": "x"}]}
        )


def test_increment_next_cell():
    p = pack()
    prop = propose_increment(p, NPS_EMP | {"joining_date": "2020-06-01"}, __import__("datetime").date(2025, 7, 1))
    assert prop.eligible and prop.cell_before == 1 and prop.pay_after == Decimal(57800)
    late = propose_increment(p, NPS_EMP | {"joining_date": "2025-02-01"}, __import__("datetime").date(2025, 7, 1))
    assert not late.eligible and late.reason == "service_too_short"


# --------------------------------------------------------------------- API
def _approve(owner, pack_id):
    r = owner.post(f"{S}/packs/{pack_id}/approve", json={"note": "Checked against the DA and pay GRs"})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def spack(owner):
    p = owner.post(f"{S}/packs/import-sample")
    assert p.status_code == 201 and p.json()["status"] == "draft" and p.json()["analysis_errors"] == []
    return _approve(owner, p.json()["id"])  # an owner may approve their own edit (audited)


def _emp(owner, **kw):
    fields = {
        "name_en": "Asha Patel",
        "name_gu": "આશા પટેલ",
        "employee_code": f"E{len(kw)}{kw.get('basic_pay', '')}{kw.get('pension_scheme', '')}",
        "joining_date": "2015-06-15",
        "basic_pay": "56100",
        "pay_level": "10",
        "pension_scheme": "NPS",
        "designation": "Teacher",
        **kw,
    }
    r = owner.post("/api/v1/data/employees", json={"fields": fields})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_pack_approval_maker_checker(client, owner):
    p = owner.post(f"{S}/packs/import-sample").json()
    hm = login_member(client, owner, "headmaster")
    assert hm.patch(f"{S}/packs/{p['id']}", json={"name_en": "Edited by headmaster"}).status_code == 200
    r = hm.post(f"{S}/packs/{p['id']}/approve", json={"note": "self approval"})
    assert r.status_code == 403  # last editor cannot approve
    clerk = login_member(client, owner, "clerk")
    assert clerk.post(f"{S}/packs/{p['id']}/approve", json={"note": "not allowed"}).status_code == 403
    assert clerk.get(f"{S}/packs/{p['id']}").status_code == 200  # clerk can read
    bad = copy.deepcopy(SAMPLE["definition"])
    bad["heads"][1]["formula"] = "basic * no_such_rate"
    assert hm.patch(f"{S}/packs/{p['id']}", json={"definition": bad}).json()["analysis_errors"]
    assert owner.post(f"{S}/packs/{p['id']}/approve", json={"note": "checked"}).json()["error"]["code"] == (
        "salary_pack_errors"
    )
    hm.patch(f"{S}/packs/{p['id']}", json={"definition": SAMPLE["definition"]})
    assert owner.post(f"{S}/packs/{p['id']}/approve", json={"note": "checked GRs"}).status_code == 200
    r = owner.patch(f"{S}/packs/{p['id']}", json={"name_en": "x"})
    assert r.json()["error"]["code"] == "locked"  # approved packs are frozen
    [res] = push(owner, change("salary_pack", p["id"], 3, {"name_en": "via sync"}))
    assert res["status"] == "rejected" and res["error"]["code"] == "locked"
    v2 = owner.post(f"{S}/packs/{p['id']}/new-version").json()
    assert v2["pack_version"] == 2 and v2["status"] == "draft"


def test_run_from_master_and_eol_check_lock_and_sync_freeze(client, owner, spack):
    """The API bill equals the hand-verified one: the two LWP days come from approved EOL."""
    emp = _emp(owner)
    lp = owner.post("/api/v1/leave/policies/import-sample").json()
    owner.post(f"/api/v1/leave/policies/{lp['id']}/approve", json={"note": "checked leave rules"})
    a = owner.post(
        "/api/v1/leave/applications",
        json={"employee_id": emp, "leave_type": "eol", "from_date": "2025-07-14", "to_date": "2025-07-15"},
    ).json()
    owner.post(f"/api/v1/leave/applications/{a['id']}/approve", json={})

    clerk = login_member(client, owner, "clerk")
    r = clerk.post(f"{S}/runs", json={"year": 2025, "month": 7, "city_class": "Y"})
    assert r.status_code == 201, r.text
    run = r.json()
    assert run["status"] == "draft" and "notice_gu" in run and run["pack"]["version"] == 1
    [line] = run["lines"]
    assert line["computed"]["values"]["lwp_days"] == "2"
    r = clerk.patch(f"{S}/lines/{line['id']}", json={"inputs": {"income_tax": "5000"}})
    assert r.status_code == 200, r.text
    c = r.json()["computed"]
    assert c["heads"]["basic"] == "52481" and c["totals"]["net"] == "82707"
    assert "aadhaar" not in c["master"]["employee"]
    assert clerk.patch(f"{S}/lines/{line['id']}", json={"inputs": {"bogus": 1}}).json()["error"]["code"] == (
        "unknown_inputs"
    )
    assert clerk.post(f"{S}/runs", json={"year": 2025, "month": 7}).json()["error"]["code"] == "duplicate_run"

    # second person checks; the preparer cannot
    assert clerk.post(f"{S}/runs/{run['id']}/check", json={}).status_code == 403  # no salary.check
    hm = login_member(client, owner, "headmaster")
    hm.patch(f"{S}/lines/{line['id']}", json={"inputs": {"income_tax": "5000"}})
    assert hm.post(f"{S}/runs/{run['id']}/check", json={}).status_code == 403  # now a maker
    hm2 = login_member(client, owner, "headmaster")
    r = hm2.post(f"{S}/runs/{run['id']}/check", json={"note": "Tallied with attendance"})
    assert r.status_code == 200 and r.json()["status"] == "checked"
    assert r.json()["totals"]["net"] == "82707"
    assert all(ln["status"] == "frozen" for ln in r.json()["lines"])
    assert clerk.patch(f"{S}/lines/{line['id']}", json={"inputs": {}}).json()["error"]["code"] == "locked"
    # returned for correction, then checked again and locked
    assert hm2.post(f"{S}/runs/{run['id']}/return", json={"reason": "TDS to confirm"}).json()["status"] == "draft"
    clerk.patch(f"{S}/lines/{line['id']}", json={"inputs": {"income_tax": "5000"}})
    hm2.post(f"{S}/runs/{run['id']}/check", json={})
    r = hm2.post(f"{S}/runs/{run['id']}/lock")
    assert r.status_code == 200 and r.json()["status"] == "locked"
    run = r.json()
    ln = run["lines"][0]
    # locked: no API edit, no reopen, no sync push
    assert (
        clerk.post(
            f"{S}/lines/{ln['id']}/override", json={"head": "pt", "value": 0, "reason": "exempt employee"}
        ).json()["error"]["code"]
        == "locked"
    )
    assert hm2.post(f"{S}/runs/{run['id']}/return", json={"reason": "try again"}).status_code == 403
    assert clerk.delete(f"{S}/runs/{run['id']}").status_code == 403
    [res] = push(clerk, change("salary_line", ln["id"], ln["version"], {"inputs": {"income_tax": "1"}}))
    assert res["status"] == "rejected" and res["error"]["code"] == "locked"
    [res] = push(clerk, change("salary_run", run["id"], run["version"], {"remarks": "edited offline"}))
    assert res["status"] == "rejected" and res["error"]["code"] == "locked"

    # reports
    bill = clerk.get(f"{S}/runs/{run['id']}/bill").json()
    assert bill["gross"] == "96442" and bill["net"] == "82707" and bill["employees"] == 1
    assert bill["net_in_words"].startswith("Rupees Eighty-Two Thousand Seven Hundred Seven")
    slip = clerk.get(f"{S}/lines/{ln['id']}/slip").json()
    assert slip["totals"]["net"] == "82707" and slip["employee"]["name_gu"] == "આશા પટેલ"
    x = clerk.get(f"{S}/runs/{run['id']}/export.xlsx")
    assert x.status_code == 200
    ws = load_workbook(io.BytesIO(x.content)).active
    assert ws["A1"].value.startswith("પગાર પત્રક — જુલાઈ 2025")
    headers = [c.value for c in ws[3]]
    assert "મોં.ભ." in headers and "ચોખ્ખો પગાર" in headers
    net_cell = ws.cell(row=4, column=headers.index("ચોખ્ખો પગાર") + 1)
    assert net_cell.value == 82707 and "##,##0.00" in net_cell.number_format
    st = clerk.get(f"{S}/employees/{emp}/statement", params={"fy": 2025}).json()
    assert len(st["rows"]) == 1 and st["totals"]["net"] == "82707" and st["fy"] == "2025-26"


def test_override_requires_reason_and_is_audited(client, owner, spack):
    _emp(owner)
    run = owner.post(f"{S}/runs", json={"year": 2025, "month": 8, "city_class": "Y"}).json()
    line = run["lines"][0]
    r = owner.post(f"{S}/lines/{line['id']}/override", json={"head": "hra", "value": 9000})
    assert r.status_code == 400 and r.json()["error"]["code"] == "reason_required"
    r = owner.post(f"{S}/lines/{line['id']}/override", json={"head": "hra", "value": 9000, "reason": "Govt quarters"})
    assert r.status_code == 200
    c = r.json()["computed"]
    assert c["heads"]["hra"] == "9000"
    # gross = 56100 + 30855 + 9000 + 1000 + 3600
    assert c["totals"]["gross"] == "100555"
    assert r.json()["overrides"]["hra"]["reason"] == "Govt quarters"
    audit = owner.get("/api/v1/audit", params={"entity": "salary_line", "record_id": line["id"]}).json()
    [ev] = [e for e in audit if e["action"] == "salary_line.override"]
    assert ev["details"]["reason"] == "Govt quarters" and ev["details"]["value"] == 9000
    r = owner.post(f"{S}/lines/{line['id']}/override", json={"head": "hra", "value": None})
    assert r.json()["computed"]["heads"]["hra"] == "11220" and r.json()["overrides"] == {}
    assert (
        owner.post(f"{S}/lines/{line['id']}/override", json={"head": "nope", "value": 1, "reason": "xxxxx"}).json()[
            "error"
        ]["code"]
        == "unknown_head"
    )


def test_increment_creates_submitted_service_event(client, owner, spack):
    emp = _emp(owner, joining_date="2018-06-01")
    _emp(owner, employee_code="NEW1", joining_date="2026-03-01", basic_pay="35400", pay_level="6")
    prev = owner.get(f"{S}/increments", params={"year": 2026}).json()
    assert prev["date"] == "2026-07-01"
    rows = {r["employee_id"]: r for r in prev["rows"]}
    assert rows[emp]["eligible"] and rows[emp]["pay_after"] == "57800"
    assert [r["reason"] for r in prev["rows"] if r["employee_id"] != emp] == ["service_too_short"]
    clerk = login_member(client, owner, "clerk")
    r = clerk.post(f"{S}/increments", json={"year": 2026, "employee_ids": [emp], "order_number": "INC/2026/1"})
    assert r.status_code == 201, r.text
    [ev] = r.json()["created"]
    assert ev["event_type"] == "increment" and ev["status"] == "submitted" and ev["effective_date"] == "2026-07-01"
    assert ev["details"]["pay_before"] == "56100" and ev["details"]["pay_after"] == "57800"
    assert owner.get(f"/api/v1/data/employees/{emp}").json()["basic_pay"] == "56100.00"  # master unchanged
    again = clerk.post(f"{S}/increments", json={"year": 2026, "employee_ids": [emp]}).json()
    assert again["created"] == [] and again["skipped"][0]["reason"] == "already_entered"


def test_arrears_difference_for_da_revision(client, owner, spack):
    """DA 55% → 58% for July–August 2025, basic 56,100 (NPS, Y city), full months.
    July drawn from the locked July run, August from the base pack (no run).
    Per month: DA 32,538 − 30,855 = 1,683; NPS ⌈8,863.8⌉ − ⌈8,695.5⌉ = 8,864 − 8,696 = 168;
    employer ⌈12,409.32⌉ − ⌈12,173.7⌉ = 236; net 1,683 − 168 = 1,515. Two months: ×2."""
    _emp(owner)
    run = owner.post(f"{S}/runs", json={"year": 2025, "month": 7, "city_class": "Y"}).json()
    hm = login_member(client, owner, "headmaster")
    hm.post(f"{S}/runs/{run['id']}/check", json={})
    assert hm.post(f"{S}/runs/{run['id']}/lock").json()["status"] == "locked"

    v2 = owner.post(f"{S}/packs/{spack['id']}/new-version").json()
    d = copy.deepcopy(v2["definition"])
    next(p for p in d["parameters"] if p["key"] == "da_rate")["value"] = 58
    owner.patch(f"{S}/packs/{v2['id']}", json={"definition": d})
    _approve(hm, v2["id"])
    r = owner.post(
        f"{S}/arrears",
        json={
            "year": 2025,
            "month": 10,
            "pack_id": v2["id"],
            "base_pack_id": spack["id"],
            "period_from": "2025-07-01",
            "period_to": "2025-08-31",
            "city_class": "Y",
            "title": "DA arrears 55% → 58%",
        },
    )
    assert r.status_code == 201, r.text
    arr = r.json()
    assert arr["kind"] == "arrear" and arr["status"] == "draft"
    c = arr["lines"][0]["computed"]
    assert [m["source"] for m in c["months"]] == ["locked_run", "base_pack"]
    assert c["months"][0]["difference"]["da"] == "1683" and c["months"][0]["difference"]["hra"] == "0"
    assert c["heads"]["da"] == "3366" and c["heads"]["nps"] == "336" and c["heads"]["nps_employer"] == "472"
    assert c["totals"]["net"] == "3030"
    assert arr["totals"]["net"] == "3030"
    # an arrear line can be overridden with a reason too
    r = owner.post(
        f"{S}/lines/{arr['lines'][0]['id']}/override", json={"head": "nps", "value": 340, "reason": "NPS per CRA"}
    )
    assert r.json()["computed"]["totals"]["net"] == "3026"


def test_tenant_isolation_and_permissions(client, owner, spack):
    _emp(owner)
    run = owner.post(f"{S}/runs", json={"year": 2025, "month": 9}).json()
    other = register(client, org="Other School")
    assert other.get(f"{S}/runs/{run['id']}").status_code == 404
    assert other.get(f"{S}/lines/{run['lines'][0]['id']}/slip").status_code == 404
    assert other.get(f"{S}/runs").json() == []
    assert other.get(f"{S}/packs").json() == []
    r = other.post(f"{S}/runs", json={"year": 2025, "month": 9})
    assert r.json()["error"]["code"] == "no_salary_pack"
    viewer = login_member(client, owner, "viewer")
    assert viewer.get(f"{S}/runs/{run['id']}").status_code == 403
    acc = login_member(client, owner, "accountant")
    assert acc.get(f"{S}/runs/{run['id']}").status_code == 200
    assert acc.post(f"{S}/packs/import-sample").status_code == 403  # no salary.rules.manage
