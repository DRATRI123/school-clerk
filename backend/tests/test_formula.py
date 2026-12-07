import datetime as dt
from decimal import Decimal

import pytest

from app.formula import (
    CircularReferenceError,
    FormulaError,
    FormulaLimitError,
    FormulaSyntaxError,
    dependents,
    describe_functions,
    evaluate,
    parse,
    references,
    topological_order,
    validate,
)

D = Decimal
TODAY = dt.date(2026, 12, 7)


def ev(src, ctx=None, **kw):
    kw.setdefault("today", TODAY)
    return evaluate(src, ctx or {}, **kw)


class TestArithmetic:
    def test_salary_example_from_spec(self):
        ctx = {"basic_salary": 45000, "da_rate": 58, "hra_rate": 10, "total_deductions": D("5200.50")}
        da = ev("basic_salary * da_rate / 100", ctx)
        hra = ev("basic_salary × hra_rate ÷ 100", ctx)
        assert da == D("26100") and hra == D("4500")
        ctx.update(da_amount=da, hra_amount=hra)
        gross = ev("basic_salary + da_amount + hra_amount", ctx)
        assert gross == D("75600")
        ctx["gross_salary"] = gross
        assert ev("gross_salary - total_deductions", ctx) == D("70399.50")

    def test_decimal_exactness_no_float_artifacts(self):
        assert ev("0.1 + 0.2") == D("0.3")
        assert ev("x + y", {"x": 0.1, "y": 0.2}) == D("0.3")

    def test_precedence_and_power(self):
        assert ev("2 + 3 * 4") == 14
        assert ev("(2 + 3) * 4") == 20
        assert ev("2 ^ 3 ^ 2") == 512  # right assoc
        assert ev("-2 ^ 2") == -4
        assert ev("10 % 3") == 1
        assert ev("2 ^ -1") == D("0.5")

    def test_division_by_zero(self):
        with pytest.raises(FormulaError) as e:
            ev("5 / (3 - 3)")
        assert e.value.code == "division_by_zero"

    def test_percent_and_rounding(self):
        assert ev("PERCENT(45000, 58)") == D("26100")
        assert ev("ROUND(2.5)") == 3  # half-up, not banker's
        assert ev("ROUND(-2.5)") == -3
        assert ev("ROUND(1234.5678, 2)") == D("1234.57")
        assert ev("ROUND(1234, -2)") == 1200
        assert ev("MROUND(26104, 10)") == 26100
        assert ev("MROUND(26105, 10)") == 26110
        assert ev("ROUNDUP(10.01)") == 11
        assert ev("ROUNDDOWN(10.99)") == 10
        assert ev("CEILING(101, 50)") == 150
        assert ev("FLOOR(149, 50)") == 100

    def test_aggregates_over_repeating_table(self):
        ctx = {
            "deductions": [
                {"name": "GPF", "amount": 3000},
                {"name": "PT", "amount": 200},
                {"name": "Other", "amount": None},
            ]
        }
        assert ev("SUM(deductions.amount)", ctx) == 3200
        assert ev("COUNT(deductions.amount)", ctx) == 2
        assert ev("MAX(deductions.amount)", ctx) == 3000
        assert ev("AVG(deductions.amount)", ctx) == 1600
        assert ev("SUM(1, 2, 3)") == 6
        assert ev("ABS(-5)") == 5

    def test_blank_handling_is_explicit(self):
        with pytest.raises(FormulaError) as e:
            ev("a + 1", {"a": None})
        assert e.value.code == "blank_value"
        assert ev("a + 1", {"a": None}, blank_as_zero=True) == 1
        assert ev("COALESCE(a, 0) + 1", {"a": None}) == 1
        assert ev("ISBLANK(a)", {"a": None}) is True


class TestLogic:
    def test_if_spec_example(self):
        src = 'IF(YEARS_BETWEEN(employee.appointment_date, TODAY()) >= 10, "Eligible for review", "Not yet eligible")'
        assert ev(src, {"employee": {"appointment_date": dt.date(2010, 6, 15)}}) == "Eligible for review"
        assert ev(src, {"employee": {"appointment_date": dt.date(2020, 6, 15)}}) == "Not yet eligible"

    def test_if_is_lazy(self):
        assert ev("IF(TRUE, 1, 1/0)") == 1

    def test_boolean_operators(self):
        assert ev("1 < 2 AND 3 > 2") is True
        assert ev("1 > 2 OR NOT (3 > 2)") is False
        assert ev("1 < 2 && !(2 = 3)") is True
        assert ev("AND(TRUE, OR(FALSE, TRUE))") is True
        assert ev("1 <> 2") is True

    def test_ifs(self):
        src = 'IFS(lvl >= 10, "A", lvl >= 5, "B", "C")'
        assert ev(src, {"lvl": 12}) == "A"
        assert ev(src, {"lvl": 6}) == "B"
        assert ev(src, {"lvl": 1}) == "C"

    def test_type_errors(self):
        with pytest.raises(FormulaError) as e:
            ev('1 + "a"')
        assert e.value.code == "type_error"
        with pytest.raises(FormulaError):
            ev('1 < "a"')
        with pytest.raises(FormulaError):
            ev("IF(5, 1, 2)")


class TestDates:
    def test_years_months_days(self):
        ctx = {"j": dt.date(1995, 7, 1), "r": dt.date(2026, 6, 30)}
        assert ev("YEARS_BETWEEN(j, r)", ctx) == 30
        assert ev("MONTHS_BETWEEN(j, r)", ctx) == 371
        assert ev("DATEDIFF(j, r)", ctx) == (ctx["r"] - ctx["j"]).days
        assert ev("SERVICE_PERIOD(j, r, TRUE)", ctx) == "31 years, 0 months, 0 days"
        assert ev('SERVICE_PERIOD(j, r, FALSE, "gu")', ctx) == "30 વર્ષ, 11 માસ, 29 દિવસ"

    def test_month_end_and_leap(self):
        assert ev("ADD_MONTHS(DATE(2024, 1, 31), 1)") == dt.date(2024, 2, 29)
        assert ev("ADD_MONTHS(DATE(2025, 1, 31), 1)") == dt.date(2025, 2, 28)
        assert ev("ADD_YEARS(DATE(2024, 2, 29), 1)") == dt.date(2025, 2, 28)
        assert ev("EOMONTH(DATE(2024, 2, 10))") == dt.date(2024, 2, 29)
        assert ev("EOMONTH(DATE(2024, 2, 10), -1)") == dt.date(2024, 1, 31)
        assert ev("IS_LEAP_YEAR(2000)") is True and ev("IS_LEAP_YEAR(1900)") is False
        assert ev("MONTHS_BETWEEN(DATE(2025,1,31), DATE(2025,2,28))") == 1
        assert ev("MONTHS_BETWEEN(DATE(2025,1,15), DATE(2025,2,14))") == 0

    def test_age_and_retirement(self):
        ctx = {"dob": dt.date(1968, 8, 15)}
        assert ev("AGE(dob)", ctx) == 58
        assert ev("AGE(dob, DATE(2026, 8, 14))", ctx) == 57
        assert ev("RETIREMENT_DATE(dob, 58)", ctx) == dt.date(2026, 8, 31)
        assert ev("RETIREMENT_DATE(DATE(1968, 8, 1), 58)") == dt.date(2026, 7, 31)
        assert ev('RETIREMENT_DATE(dob, 58, "BIRTHDAY")', ctx) == dt.date(2026, 8, 14)
        with pytest.raises(FormulaError):
            ev('RETIREMENT_DATE(dob, 58, "WHATEVER")', ctx)

    def test_financial_year(self):
        assert ev("FINANCIAL_YEAR(DATE(2026, 3, 31))") == "2025-26"
        assert ev("FINANCIAL_YEAR(DATE(2026, 4, 1))") == "2026-27"
        assert ev("FY_END(DATE(2026, 12, 7))") == dt.date(2027, 3, 31)
        assert ev("FY_START(DATE(2026, 1, 7))") == dt.date(2025, 4, 1)

    def test_date_arithmetic_and_text(self):
        assert ev("DATE(2026,1,10) - DATE(2026,1,1)") == 9
        assert ev("DATE(2026,1,1) + 30") == dt.date(2026, 1, 31)
        assert ev('TEXT(DATE(2026,4,1), "DD/MM/YYYY")') == "01/04/2026"
        assert ev('YEARS_BETWEEN("01/04/2000", "31/03/2026")') == 25  # Indian date text accepted
        assert ev('TEXT(12345678.5, "#,##,##0.00")') == "1,23,45,678.50"
        assert ev('"Service: " & 10 & " years"') == "Service: 10 years"


class TestReferences:
    def test_lookup_uses_resolver_and_permissions(self):
        def resolver(entity, rid, field):
            if field == "aadhaar":
                raise PermissionError
            return {"school": {"udise_code": "24070100101"}}[entity][field]

        assert ev('LOOKUP("school", "udise_code")', resolver=resolver) == "24070100101"
        with pytest.raises(FormulaError) as e:
            ev('LOOKUP("employee", "aadhaar")', resolver=resolver)
        assert e.value.code == "forbidden"
        with pytest.raises(FormulaError) as e:
            ev('LOOKUP("school", "udise_code")')
        assert e.value.code == "no_resolver"

    def test_unknown_field_and_aliases(self):
        with pytest.raises(FormulaError) as e:
            ev("nope + 1")
        assert e.value.code == "unknown_field"
        assert ev("{Basic Pay} * 2", {"basic_pay": 10}, aliases={"Basic Pay": "basic_pay"}) == 20

    def test_gujarati_identifiers_and_digits(self):
        assert ev("મૂળ_પગાર + ૧૦", {"મૂળ_પગાર": 5}) == 15


class TestSafety:
    @pytest.mark.parametrize(
        "src",
        [
            "__import__('os').system('ls')",
            "().__class__",
            "open('x')",
            "eval('1')",
            "x.__class__",
        ],
    )
    def test_no_code_execution(self, src):
        with pytest.raises(FormulaError):
            ev(src, {"x": 1})

    def test_limits(self):
        with pytest.raises(FormulaLimitError):
            parse("(" * 100 + "1" + ")" * 100)
        with pytest.raises(FormulaLimitError):
            parse("1" + "+1" * 3000)
        with pytest.raises(FormulaLimitError):
            ev("10 ^ 5000")
        with pytest.raises(FormulaLimitError):
            ev("x" + "&x" * 50, {"x": "a" * 1000})

    def test_syntax_errors_have_positions(self):
        with pytest.raises(FormulaSyntaxError) as e:
            parse("1 + * 2")
        assert e.value.position == 4
        with pytest.raises(FormulaSyntaxError):
            parse('"unterminated')
        with pytest.raises(FormulaSyntaxError):
            parse("")


class TestAnalysis:
    def test_validate_reports_all_problems(self):
        tree, errors = validate("FOO(a) + ROUND() + b", known_fields={"a"})
        codes = sorted(e["code"] for e in errors)
        assert codes == ["arity", "unknown_field", "unknown_function"]
        tree, errors = validate("employee.dob + x", known_fields={"employee.*", "x"})
        assert errors == []

    def test_references(self):
        assert references(parse("IF(a > b.c, SUM(t.x), 0)")) == {"a", "b.c", "t.x"}

    def test_topological_order_and_cycles(self):
        deps = {"gross": {"basic", "da", "hra"}, "da": {"basic", "da_rate"}, "hra": {"basic"}, "net": {"gross", "ded"}}
        order = topological_order(deps)
        assert order.index("da") < order.index("gross") < order.index("net")
        with pytest.raises(CircularReferenceError) as e:
            topological_order({"a": {"b"}, "b": {"c"}, "c": {"a"}})
        assert e.value.cycle[0] == e.value.cycle[-1]
        with pytest.raises(CircularReferenceError):
            topological_order({"a": {"a"}})

    def test_dependents(self):
        deps = {"da": {"basic"}, "gross": {"basic", "da"}, "net": {"gross"}, "other": {"x"}}
        assert dependents(deps, {"basic"}) == {"da", "gross", "net"}

    def test_function_docs_are_bilingual(self):
        docs = describe_functions()
        assert all(d["description_en"] and d["description_gu"] for d in docs)
        assert {"IF", "SUM", "YEARS_BETWEEN", "LOOKUP", "REFERENCE"} <= {d["name"] for d in docs}
