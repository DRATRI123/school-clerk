"""Salary extensions: income-tax packs, declarations, projection and TDS copy; head
min/max caps; pay fixation on promotion; applying approved pay changes to the
employee master; bank advice."""

import copy
import csv
import io
import json
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook

from app.salary.engine import compute_bill, propose_fixation
from app.salary.pack import SalaryPackDefinition
from app.salary.tax import TaxInputs, TaxPackDefinition, compute_regime

from .conftest import login_member
from .test_salary import S, _approve, _emp, master, pack
from .test_sync import change, push

TAX = json.loads(
    (Path(__file__).parent.parent / "app/salary/packs/income_tax_fy2025_26_sample.json").read_text("utf-8")
)
T = f"{S}/tax"
D = Decimal


def tax_pack() -> TaxPackDefinition:
    return TaxPackDefinition.model_validate(copy.deepcopy(TAX["definition"]))


def amounts(result) -> dict:
    return {x["key"]: x["amount"] for x in result.lines}


EARN = {"basic", "da", "hra", "medical", "transport"}


# ------------------------------------------------------------------ tax engine
def test_old_regime_hand_verified():
    """Old regime, FY 2025-26 sample pack (VERIFY values), age 45, non-metro, rent ₹1,20,000.

    Annual salary heads: basic 4,80,000; DA 2,64,000; HRA 96,000; medical 12,000;
    transport 21,600 → gross 8,73,600. GPF 28,800, PT 2,400. Declared: 80C ₹1,00,000,
    80D ₹30,000; other income ₹10,000.

        HRA exempt = least of  actual 96,000
                               rent − 10% of (basic + DA) = 1,20,000 − 74,400 = 45,600
                               40% of (basic + DA)        = 2,97,600          → 45,600
        salary after exemption 8,73,600 − 45,600                     = 8,28,000
        standard deduction 50,000; professional tax 2,400            → 7,75,600
        + other income 10,000                     gross total income = 7,85,600
        80C  = GPF 28,800 + 1,00,000 = 1,28,800 (cap 1,50,000)
        80D  = 30,000 capped at 25,000;  VI-A total 1,53,800
        total income 7,85,600 − 1,53,800 = 6,31,800 (already a multiple of ₹10)
        tax  2.5–5 L @5% = 12,500; 5 L–6,31,800 @20% = 26,360        → 38,860
        rebate 87A: income above ₹5 lakh                              →      0
        cess 4% = 1,554.40; 40,414.40 rounded to ₹10                  → 40,410
    """
    inp = TaxInputs(
        heads={
            "basic": D(480000),
            "da": D(264000),
            "hra": D(96000),
            "medical": D(12000),
            "transport": D(21600),
            "gpf": D(28800),
            "pt": D(2400),
        },
        earning_heads=EARN,
        rent_paid=D(120000),
        other_income=D(10000),
        declared={"sec_80c": D(100000), "sec_80d": D(30000)},
        age=45,
    )
    r = compute_regime(tax_pack(), "old", inp)
    a = amounts(r)
    assert a["gross_salary"] == "873600" and a["hra_exemption"] == "45600"
    assert a["salary_after_exemptions"] == "828000" and a["income_from_salary"] == "775600"
    assert a["gross_total_income"] == "785600"
    assert a["ded_sec_80c"] == "128800" and a["ded_sec_80d"] == "25000" and a["total_deductions"] == "153800"
    assert a["total_income"] == "631800" and a["tax_on_income"] == "38860" and a["rebate_87a"] == "0"
    assert a["cess"] == "1554.4" and r.total_tax == D(40410)
    # the same person under the new regime: no HRA exemption, no PT, no 80C/80D
    # 8,73,600 − 75,000 + 10,000 = 8,08,600; tax 20,000 + 860 = 20,860, fully rebated (≤ ₹12 lakh)
    n = compute_regime(tax_pack(), "new", inp)
    assert amounts(n)["total_income"] == "808600" and amounts(n)["tax_on_income"] == "20860"
    assert n.total_tax == 0
    # a senior citizen (60+) gets the higher exemption limit: 3–5 L @5% = 10,000
    assert amounts(compute_regime(tax_pack(), "old", _with_age(inp, 62)))["tax_on_income"] == "36360"


def _with_age(inp: TaxInputs, age: int) -> TaxInputs:
    return TaxInputs(**{**inp.__dict__, "age": age})


def test_new_regime_hand_verified_and_marginal_relief():
    """New regime, sample pack (VERIFY values).

    (a) gross salary 14,50,000 → − 75,000 = 13,75,000;
        4–8 L @5% 20,000 + 8–12 L @10% 40,000 + 12–13.75 L @15% 26,250 = 86,250;
        income above ₹12 lakh, and 86,250 < 1,75,000 so no marginal relief;
        cess 3,450 → 89,700.
    (b) gross 12,85,000 → 12,10,000; tax 20,000 + 40,000 + 1,500 = 61,500;
        marginal relief limits tax to the 10,000 above ₹12 lakh (rebate 51,500); cess 400 → 10,400.
    (c) gross 50,85,000 → 50,10,000; tax 10,83,000; surcharge 10% = 1,08,300, limited by
        marginal relief to (10,80,000 at ₹50 lakh + 10,000) − 10,83,000 = 7,000;
        cess 4% of 10,90,000 = 43,600 → 11,33,600.
    """
    tp = tax_pack()

    def run(gross):
        return compute_regime(tp, "new", TaxInputs(heads={"basic": D(gross)}, earning_heads={"basic"}, age=40))

    a = run(1450000)
    assert amounts(a)["total_income"] == "1375000" and amounts(a)["tax_on_income"] == "86250"
    assert amounts(a)["rebate_87a"] == "0" and a.total_tax == D(89700)
    b = run(1285000)
    assert amounts(b)["tax_on_income"] == "61500" and amounts(b)["rebate_87a"] == "51500"
    assert b.total_tax == D(10400)
    c = run(5085000)
    assert amounts(c)["tax_on_income"] == "1083000" and amounts(c)["surcharge"] == "7000"
    assert c.total_tax == D(1133600)


def test_tax_pack_validation():
    d = copy.deepcopy(TAX["definition"])
    d["regimes"]["new"]["slabs"][-1]["upto"] = 9999999
    with pytest.raises(ValueError):
        TaxPackDefinition.model_validate(d)
    d = copy.deepcopy(TAX["definition"])
    d["regimes"]["old"]["deductions"].append("nope")
    with pytest.raises(ValueError):
        TaxPackDefinition.model_validate(d)
    d = copy.deepcopy(TAX["definition"])
    del d["regimes"]["old"]
    with pytest.raises(ValueError):
        TaxPackDefinition.model_validate(d)


# ------------------------------------------------------------- caps and fixation
def test_head_min_max_caps_after_rounding():
    """HRA (Y city, 20%) on basic 56,100 = 11,220. Ceiling 10,000 → 10,000;
    floor 12,000 → 12,000; a floor does not turn a nil head into an amount."""
    emp = {"basic_pay": "56100", "pay_level": "10", "pension_scheme": "NPS"}

    def with_caps(**caps):
        d = copy.deepcopy(pack().model_dump(mode="json"))
        for h in d["heads"]:
            if h["key"] in caps:
                h.update(caps[h["key"]])
        return SalaryPackDefinition.model_validate(d)

    p = with_caps(hra={"max_amount": 10000})
    r = compute_bill(p, master(p, emp), {})
    assert r.ok and r.heads["hra"] == "10000" and r.totals["gross"] == "101555"  # 56100+30855+10000+1000+3600
    p = with_caps(hra={"min_amount": 12000}, gpf={"min_amount": 500})
    r = compute_bill(p, master(p, emp), {})
    assert r.heads["hra"] == "12000" and r.heads["gpf"] == "0"  # NPS member: GPF stays nil
    with pytest.raises(ValueError):
        with_caps(hra={"min_amount": 5000, "max_amount": 4000})


def test_pay_fixation_hand_verified():
    """Sample rule (VERIFY): one notional increment in the present level, then the equal or
    next higher cell of the promotion level.

        Level 6 cell 1 ₹35,400 → notional cell 2 ₹36,500 → level 7: first cell ≥ 36,500 is
        cell 1 ₹39,900.
        Level 7 cell 5 ₹44,900 → notional cell 6 ₹46,200 → level 8 has ₹46,200 (cell 2):
        equal → ₹46,200; with placement "next_higher" → cell 3 ₹47,600.
    """
    p = pack()
    a = propose_fixation(p, {"basic_pay": "35400", "pay_level": "6"}, "7")
    assert a.ok and a.notional_pay == 36500 and (a.cell_after, a.pay_after) == (1, 39900)
    b = propose_fixation(p, {"basic_pay": "44900", "pay_level": "Level 7"}, "8")
    assert b.ok and b.notional_cell == 6 and (b.cell_after, b.pay_after) == (2, 46200)
    d = p.model_dump(mode="json")
    d["pay_fixation"]["placement"] = "next_higher"
    c = propose_fixation(SalaryPackDefinition.model_validate(d), {"basic_pay": "44900", "pay_level": "7"}, "8")
    assert (c.cell_after, c.pay_after) == (3, 47600)
    assert propose_fixation(p, {"basic_pay": "44900", "pay_level": "7"}, "7").reason == "same_level"
    assert propose_fixation(p, {"basic_pay": "44901", "pay_level": "7"}, "8").reason == "basic_not_in_matrix"


# --------------------------------------------------------------------- API
@pytest.fixture
def spack(owner):
    p = owner.post(f"{S}/packs/import-sample").json()
    return _approve(owner, p["id"])


@pytest.fixture
def tpack(owner):
    p = owner.post(f"{T}/packs/import-sample")
    assert p.status_code == 201 and p.json()["status"] == "draft" and p.json()["errors"] == []
    r = owner.post(f"{T}/packs/{p.json()['id']}/approve", json={"note": "Checked against Finance Act 2025"})
    assert r.status_code == 200, r.text
    return r.json()


def test_tax_pack_maker_checker_and_freeze(client, owner):
    p = owner.post(f"{T}/packs/import-sample").json()
    assert p["fy"] == 2025 and p["fy_label"] == "2025-26" and "notice_gu" in p
    clerk = login_member(client, owner, "clerk")
    assert clerk.post(f"{T}/packs/import-sample").status_code == 403  # no salary.tax.manage
    assert clerk.get(f"{T}/packs/{p['id']}").status_code == 200
    hm = login_member(client, owner, "headmaster")
    assert hm.patch(f"{T}/packs/{p['id']}", json={"name_en": "Edited"}).status_code == 200
    assert hm.post(f"{T}/packs/{p['id']}/approve", json={"note": "self approval"}).status_code == 403
    bad = copy.deepcopy(TAX["definition"])
    bad["cess_percent"] = 400
    assert hm.patch(f"{T}/packs/{p['id']}", json={"definition": bad}).status_code == 422
    r = owner.post(f"{T}/packs/{p['id']}/approve", json={"note": "Checked slabs"})
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert owner.patch(f"{T}/packs/{p['id']}", json={"name_en": "x"}).json()["error"]["code"] == "locked"
    [res] = push(owner, change("tax_pack", p["id"], r.json()["version"], {"name_en": "via sync"}))
    assert res["status"] == "rejected" and res["error"]["code"] == "locked"
    v2 = owner.post(f"{T}/packs/{p['id']}/new-version").json()
    assert v2["pack_version"] == 2 and v2["status"] == "draft"


def test_declaration_validation_verify_and_strict_sync(client, owner, tpack):
    emp = _emp(owner)
    clerk = login_member(client, owner, "clerk")
    body = {"employee_id": emp, "fy": 2025, "regime": "old", "rent_paid": "120000", "investments": {"sec_80c": 50000}}
    bad = clerk.post(f"{T}/declarations", json=body | {"investments": {"bogus": 1}})
    assert bad.json()["error"]["code"] == "unknown_deduction"
    r = clerk.post(f"{T}/declarations", json=body)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["status"] == "draft" and d["investments"] == {"sec_80c": "50000"} and D(d["rent_paid"]) == 120000
    assert clerk.post(f"{T}/declarations", json=body).json()["error"]["code"] == "duplicate"
    # a clerk cannot verify, nor set the status by sync
    assert clerk.post(f"{T}/declarations/{d['id']}/verify").status_code == 403
    [res] = push(clerk, change("tax_declaration", d["id"], d["version"], {"status": "verified"}))
    assert res["status"] == "rejected"
    hm = login_member(client, owner, "headmaster")
    v = hm.post(f"{T}/declarations/{d['id']}/verify")
    assert v.status_code == 200 and v.json()["status"] == "verified"
    assert clerk.patch(f"{T}/declarations/{d['id']}", json={"regime": "new"}).json()["error"]["code"] == "locked"
    [res] = push(clerk, change("tax_declaration", d["id"], v.json()["version"], {"regime": "new"}))
    assert res["status"] == "rejected" and res["error"]["code"] == "locked"
    r = hm.post(f"{T}/declarations/{d['id']}/reopen", json={"reason": "New rent receipts"})
    assert r.json()["status"] == "draft"
    assert clerk.patch(f"{T}/declarations/{d['id']}", json={"regime": "new"}).json()["regime"] == "new"


def test_projection_suggested_tds_and_apply(client, owner, spack, tpack):
    """Level 12, basic ₹78,800, NPS, Y city; sample salary pack: monthly gross
    78,800 + DA 43,340 + HRA 15,760 + 1,000 + 3,600 = 1,42,500 → ₹17,10,000 for the year.
    New regime (no declaration → pack default): 17,10,000 − 75,000 = 16,35,000;
    tax 20,000 + 40,000 + 60,000 + 35,000 × 20% = 1,27,000; cess 5,080 → 1,32,080.
    April is locked with ₹10,000 TDS: balance 1,22,080 over 11 months = 11,098.18 → ₹11,099 (up).
    Old regime: − 50,000 − PT 2,400 = 16,57,600; 80C = NPS 12 × 12,214 = 1,46,568 →
    15,11,032 → 15,11,030; tax 12,500 + 1,00,000 + 1,53,309 = 2,65,809; cess 10,632.36 → 2,76,440.
    """
    emp = _emp(owner, employee_code="L12", basic_pay="78800", pay_level="12", date_of_birth="1980-05-10")
    run = owner.post(f"{S}/runs", json={"year": 2025, "month": 4, "city_class": "Y"}).json()
    owner.patch(f"{S}/lines/{run['lines'][0]['id']}", json={"inputs": {"income_tax": "10000"}})
    hm = login_member(client, owner, "headmaster")
    hm.post(f"{S}/runs/{run['id']}/check", json={})
    assert hm.post(f"{S}/runs/{run['id']}/lock").json()["status"] == "locked"
    may = owner.post(f"{S}/runs", json={"year": 2025, "month": 5, "city_class": "Y"}).json()

    clerk = login_member(client, owner, "clerk")
    r = clerk.get(f"{T}/projection", params={"employee_id": emp, "fy": 2025})
    assert r.status_code == 200, r.text
    pj = r.json()
    assert pj["regime"] == "new" and pj["age"] == 45 and {"code": "no_declaration"} in pj["warnings"]
    assert [m["source"] for m in pj["months"]].count("drawn") == 1 and len(pj["months"]) == 12
    assert pj["months"][1]["city_class"] == "Y"  # projected with the city class of the locked run
    new = {x["key"]: x["amount"] for x in pj["results"]["new"]["lines"]}
    assert new["gross_salary"] == "1710000" and new["total_income"] == "1635000" and new["tax_on_income"] == "127000"
    assert pj["annual_tax"] == "132080" and pj["tds_deducted"] == "10000"
    assert pj["suggestion"] == {"balance": "122080", "months_left": 11, "monthly": "11099"}
    assert pj["results"]["old"]["total_tax"] == "276440" and pj["cheaper_regime"] == "new"
    assert pj["draft_lines"][0]["run_id"] == may["id"] and "notice_gu" in pj

    # never applied automatically: the draft May line still has no TDS
    assert may["lines"][0]["computed"]["heads"]["income_tax"] == "0"
    line_id = pj["draft_lines"][0]["line_id"]
    viewer = login_member(client, owner, "viewer")
    assert viewer.post(f"{T}/apply-tds", json={"line_id": line_id, "fy": 2025, "amount": "11099"}).status_code == 403
    r = clerk.post(f"{T}/apply-tds", json={"line_id": line_id, "fy": 2025, "amount": "11099", "suggested": "11099"})
    assert r.status_code == 200, r.text
    assert r.json()["computed"]["heads"]["income_tax"] == "11099"
    audit = owner.get("/api/v1/audit", params={"entity": "salary_line", "record_id": line_id}).json()
    [ev] = [e for e in audit if e["action"] == "salary_line.apply_tds"]
    assert ev["details"]["amount"] == "11099" and ev["details"]["previous"] is None
    # locked runs cannot receive a TDS
    locked_line = run["lines"][0]["id"]
    r = clerk.post(f"{T}/apply-tds", json={"line_id": locked_line, "fy": 2025, "amount": "1"})
    assert r.json()["error"]["code"] == "locked"

    # a declaration choosing the old regime changes the chosen tax
    clerk.post(f"{T}/declarations", json={"employee_id": emp, "fy": 2025, "regime": "old"})
    pj = clerk.get(f"{T}/projection", params={"employee_id": emp, "fy": 2025}).json()
    assert pj["regime"] == "old" and pj["annual_tax"] == "276440"
    x = clerk.get(f"{T}/projection.xlsx", params={"employee_id": emp, "fy": 2025, "lang": "en"})
    assert x.status_code == 200
    wb = load_workbook(io.BytesIO(x.content))
    ws = wb["Computation"]
    assert ws["A1"].value.startswith("Income-tax computation (estimate)")
    rows = {ws.cell(row=i, column=1).value: ws.cell(row=i, column=4).value for i in range(4, ws.max_row + 1)}
    assert rows["Gross salary"] == 1710000 and rows["Tax payable for the year (rounded)"] == 132080
    assert wb["Months"].max_row == 13


def test_projection_needs_approved_tax_pack(client, owner, spack):
    emp = _emp(owner)
    r = owner.get(f"{T}/projection", params={"employee_id": emp, "fy": 2025})
    assert r.json()["error"]["code"] == "no_tax_pack"


def test_fixation_then_explicit_apply_to_master(client, owner, spack):
    emp = _emp(owner, employee_code="FIX", basic_pay="35400", pay_level="6")
    clerk = login_member(client, owner, "clerk")
    body = {"employee_id": emp, "new_level": "7", "effective_date": "2025-09-01"}
    pv = clerk.post(f"{S}/fixation/preview", json=body).json()
    assert pv["ok"] and pv["pay_after"] == "39900" and pv["rule"]["notional_increments"] == 1
    r = clerk.post(f"{S}/fixation", json=body | {"order_number": "PRO/1"})
    assert r.status_code == 201, r.text
    ev = r.json()
    assert ev["status"] == "submitted" and ev["event_type"] == "promotion"
    assert ev["details"]["pay_after"] == "39900" and ev["details"]["pay_level"] == "7"
    assert clerk.post(f"{S}/fixation", json=body).json()["error"]["code"] == "duplicate_event"
    bad = clerk.post(f"{S}/fixation", json=body | {"new_level": "99", "effective_date": "2025-10-01"})
    assert bad.json()["error"]["details"]["reason"] == "unknown_new_level"
    assert owner.get(f"/api/v1/data/employees/{emp}").json()["basic_pay"] == "35400.00"  # never automatic

    acc = login_member(client, owner, "accountant")
    path = f"{S}/service-events/{ev['id']}/apply-to-master"
    assert acc.post(path, json={}).status_code == 403  # not yet approved
    hm = login_member(client, owner, "headmaster")
    ap = hm.post(f"/api/v1/data/service-events/{ev['id']}/approve")
    assert ap.json()["apply_to_master"] == {
        "available": True,
        "path": f"/salary/service-events/{ev['id']}/apply-to-master",
        "permission": "employee.financial.write",
    }
    assert clerk.post(path, json={}).status_code == 403  # clerk lacks employee.financial.write
    r = acc.post(path, json={})
    assert r.status_code == 200, r.text
    e = r.json()["employee"]
    assert D(e["basic_pay"]) == 39900 and e["pay_level"] == "7"
    assert owner.get(f"/api/v1/data/employees/{emp}").json()["basic_pay"] == "39900.00"
    assert r.json()["service_event"]["details"]["applied_to_master"]["basic_pay_before"] == "35400"
    assert acc.post(path, json={}).json()["error"]["code"] == "already_applied"
    audit = owner.get("/api/v1/audit", params={"entity": "employee", "record_id": emp}).json()
    assert any(a["action"] == "employee.apply_service_event" for a in audit)

    # an increment entered against the old pay now mismatches the master: needs confirmation + reason
    inc = owner.post(
        "/api/v1/data/service-events",
        json={
            "fields": {
                "employee_id": emp,
                "event_type": "increment",
                "effective_date": "2026-07-01",
                "details": {"pay_before": "35400", "pay_after": "36500"},
                "status": "submitted",
            }
        },
    ).json()
    hm.post(f"/api/v1/data/service-events/{inc['id']}/approve")
    p2 = f"{S}/service-events/{inc['id']}/apply-to-master"
    assert acc.post(p2, json={}).json()["error"]["code"] == "pay_changed"
    assert acc.post(p2, json={"confirm_mismatch": True}).json()["error"]["code"] == "reason_required"
    r = acc.post(p2, json={"confirm_mismatch": True, "reason": "Order revised", "expected_employee_version": 1})
    assert r.json()["error"]["code"] == "version_conflict"


def test_bank_advice_masked_and_locked_only(client, app, owner, spack):
    from sqlalchemy import select

    from app.core.permissions import BUILTIN_ROLES
    from app.models import CustomRole

    _emp(owner, bank_name="SBI", bank_ifsc="SBIN0001234", bank_account_number="123456789012")
    _emp(owner, employee_code="NOBANK", basic_pay="35400", pay_level="6")
    run = owner.post(f"{S}/runs", json={"year": 2025, "month": 6, "city_class": "Y"}).json()
    assert owner.get(f"{S}/runs/{run['id']}/bank-advice").json()["error"]["code"] == "not_locked"
    hm = login_member(client, owner, "headmaster")
    hm.post(f"{S}/runs/{run['id']}/check", json={})
    hm.post(f"{S}/runs/{run['id']}/lock")

    clerk = login_member(client, owner, "clerk")  # has employee.sensitive.read
    data = clerk.get(f"{S}/runs/{run['id']}/bank-advice").json()
    assert data["accounts_shown"] and "not a bank upload" in data["title_en"]
    by = {r["employee_code"]: r for r in data["rows"]}
    sbi = next(r for r in data["rows"] if r["ifsc"] == "SBIN0001234")
    assert sbi["account"] == "••••••••9012" and "123456789012" not in json.dumps(data)
    assert by["NOBANK"]["missing"] == ["account", "ifsc"] and data["rows_missing_bank_details"] == 1
    assert D(data["total"]) == sum(D(r["net"]) for r in data["rows"])

    # a role with salary.read but without employee.sensitive.read sees no account numbers
    with app.state.sessionmaker() as s:
        s.info["bypass_tenant"] = True
        s.add(
            CustomRole(
                id=uuid.uuid4(),
                tenant_id=uuid.UUID(owner.tenant_id),
                key="viewer",
                name_en="Salary viewer",
                permissions=sorted(BUILTIN_ROLES["viewer"]["permissions"] | {"salary.read"}),
            )
        )
        s.commit()
        assert s.scalars(select(CustomRole)).first() is not None
    viewer = login_member(client, owner, "viewer")
    v = viewer.get(f"{S}/runs/{run['id']}/bank-advice").json()
    assert not v["accounts_shown"] and all(r["account"] is None for r in v["rows"])

    c = clerk.get(f"{S}/runs/{run['id']}/bank-advice", params={"format": "csv", "lang": "en"})
    assert c.status_code == 200 and c.headers["content-type"].startswith("text/csv")
    lines = list(csv.reader(io.StringIO(c.content.decode("utf-8-sig"))))
    assert lines[0][0].startswith("Bank advice — generic listing") and lines[1][-1] == "Net pay"
    x = clerk.get(f"{S}/runs/{run['id']}/bank-advice", params={"format": "xlsx"})
    ws = load_workbook(io.BytesIO(x.content)).active
    assert ws["A1"].value.startswith("બેંક એડવાઇસ")
