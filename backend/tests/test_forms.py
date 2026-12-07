import datetime as dt
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.forms.engine import analyze_form, compute_form
from app.forms.schema import FormDefinitionSchema

TODAY = dt.date(2026, 12, 7)


def salary_form(**overrides):
    d = {
        "key": "salary_slip",
        "title_en": "Salary slip",
        "title_gu": "પગાર સ્લીપ",
        "entity": "employee",
        "fields": [
            {
                "key": "employee_name",
                "type": "text",
                "label_en": "Name",
                "source": "employee.name_gu",
                "source_mode": "live",
            },
            {"key": "dob", "type": "date", "label_en": "DOB", "source": "employee.date_of_birth"},
            {
                "key": "basic",
                "type": "currency",
                "label_en": "Basic",
                "label_gu": "મૂળ પગાર",
                "source": "employee.basic_pay",
                "required": True,
                "validation": {"min": 0},
            },
            {"key": "da_rate", "type": "percentage", "label_en": "DA rate", "default": 58},
            {"key": "da", "type": "formula", "label_en": "DA", "formula": "ROUND(PERCENT(basic, da_rate), 0)"},
            {"key": "hra", "type": "formula", "label_en": "HRA", "formula": "ROUND(basic * 10 / 100, 0)"},
            {"key": "gross", "type": "formula", "label_en": "Gross", "formula": "basic + da + hra"},
            {
                "key": "deductions",
                "type": "repeating_table",
                "label_en": "Deductions",
                "columns": [
                    {"key": "name", "type": "text", "label_en": "Name"},
                    {"key": "amount", "type": "currency", "label_en": "Amount"},
                    {"key": "half", "type": "formula", "label_en": "Half", "formula": "amount / 2"},
                ],
            },
            {"key": "total_deductions", "type": "formula", "label_en": "Total", "formula": "SUM(deductions.amount)"},
            {"key": "net", "type": "formula", "label_en": "Net", "formula": "gross - total_deductions"},
            {"key": "age", "type": "formula", "label_en": "Age", "formula": "AGE(dob)"},
            {
                "key": "senior_note",
                "type": "text",
                "label_en": "Senior note",
                "visible_if": "age >= 55",
                "required": True,
            },
        ],
        "layout": [{"key": "main", "title_en": "Main", "fields": ["employee_name", "basic", "net"]}],
    }
    d.update(overrides)
    return FormDefinitionSchema.model_validate(d)


MASTER = {"employee": {"name_gu": "રમેશભાઈ પટેલ", "date_of_birth": "1975-05-20", "basic_pay": 45000}}


def test_full_salary_computation_with_master_autofill():
    form = salary_form()
    res = compute_form(
        form,
        {
            "employee_name": "typed over",
            "deductions": [{"name": "GPF", "amount": "3000"}, {"name": "PT", "amount": 200}],
        },
        MASTER,
        today=TODAY,
    )
    v = res.values
    assert v["employee_name"] == "રમેશભાઈ પટેલ"  # live mapping ignores typed value
    assert v["basic"] == Decimal("45000.00")
    assert v["da"] == 26100 and v["hra"] == 4500
    assert v["gross"] == Decimal("75600.00")
    assert v["total_deductions"] == Decimal("3200.00")
    assert v["net"] == Decimal("72400.00")
    assert v["deductions"][0]["half"] == Decimal("1500.00")
    assert v["age"] == 51
    assert res.visible["senior_note"] is False
    assert res.ok, res.errors
    net_trace = next(t for t in res.trace if t["field"] == "net")
    assert net_trace["inputs"] == {"gross": "75600", "total_deductions": "3200"}


def test_prefill_respects_user_value_and_conditional_required():
    form = salary_form()
    res = compute_form(form, {"basic": "50,000", "dob": "01/01/1960"}, MASTER, today=TODAY)
    assert res.values["basic"] == Decimal("50000.00")
    assert res.visible["senior_note"] is True
    assert res.errors["senior_note"][0]["code"] == "required"


def test_validation_errors():
    form = salary_form()
    res = compute_form(form, {"basic": "-5", "dob": "not a date"}, {"employee": {}}, today=TODAY)
    assert res.errors["basic"][0]["code"] == "min"
    assert res.errors["dob"][0]["code"] == "invalid"


def test_analysis_detects_cycles_unknowns_and_mapping_problems():
    form = FormDefinitionSchema.model_validate(
        {
            "key": "bad",
            "title_en": "Bad",
            "fields": [
                {"key": "a", "type": "formula", "label_en": "A", "formula": "b + 1"},
                {"key": "b", "type": "formula", "label_en": "B", "formula": "a + 1"},
                {"key": "c", "type": "formula", "label_en": "C", "formula": "missing_field * 2"},
                {"key": "d", "type": "date", "label_en": "D", "source": "employee.no_such_field"},
                {"key": "e", "type": "date", "label_en": "E", "source": "employee.name_en"},
            ],
        }
    )
    a = analyze_form(form)
    codes = {e["code"] for e in a.errors}
    assert {"circular_reference", "unknown_field", "missing_source", "type_mismatch"} <= codes
    res = compute_form(form, {})
    assert "__form__" in res.errors


def test_analysis_reports_mappings_and_order():
    a = analyze_form(salary_form())
    assert a.ok, a.errors
    assert a.order.index("gross") < a.order.index("net")
    m = {x["destination"]: x for x in a.mappings}
    assert m["dob"]["source"] == "employee.date_of_birth" and m["dob"]["status"] == "ok"


def test_schema_rejects_bad_definitions():
    with pytest.raises(ValidationError):
        salary_form(fields=[{"key": "Bad Key", "type": "text", "label_en": "x"}])
    with pytest.raises(ValidationError):
        salary_form(
            fields=[{"key": "a", "type": "text", "label_en": "x"}, {"key": "a", "type": "text", "label_en": "y"}]
        )
    with pytest.raises(ValidationError):
        salary_form(fields=[{"key": "f", "type": "formula", "label_en": "x"}])


def test_dependent_dropdown():
    form = FormDefinitionSchema.model_validate(
        {
            "key": "loc",
            "title_en": "Loc",
            "fields": [
                {
                    "key": "district",
                    "type": "dropdown",
                    "label_en": "District",
                    "options": [
                        {"value": "ahmedabad", "label_en": "Ahmedabad", "label_gu": "અમદાવાદ"},
                        {"value": "surat", "label_en": "Surat"},
                    ],
                },
                {
                    "key": "taluka",
                    "type": "dependent_dropdown",
                    "label_en": "Taluka",
                    "depends_on": "district",
                    "options": [
                        {"value": "daskroi", "label_en": "Daskroi", "parent": "ahmedabad"},
                        {"value": "olpad", "label_en": "Olpad", "parent": "surat"},
                    ],
                },
            ],
        }
    )
    assert compute_form(form, {"district": "surat", "taluka": "olpad"}).ok
    assert compute_form(form, {"district": "surat", "taluka": "daskroi"}).errors["taluka"][0]["code"] == "option"
