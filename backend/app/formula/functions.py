"""Whitelisted formula functions.

The registry doubles as the in-app formula documentation (Gujarati and
English), served by ``GET /api/v1/formulas/functions``.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_UP, ROUND_UP, Decimal
from typing import TYPE_CHECKING

from . import dates
from .errors import FormulaEvaluationError
from .values import as_bool, as_date, as_int, as_number, flatten, to_text

if TYPE_CHECKING:  # pragma: no cover
    from .evaluator import Evaluator


@dataclass(frozen=True)
class FunctionSpec:
    name: str
    min_args: int
    max_args: int | None
    impl: Callable
    category: str
    signature: str
    description_en: str
    description_gu: str
    lazy: bool = False  # receives (evaluator, arg_nodes) instead of values
    example: str = ""
    returns: str = "any"
    tags: tuple[str, ...] = field(default_factory=tuple)


REGISTRY: dict[str, FunctionSpec] = {}


def fn(name, min_args, max_args, *, category, signature, en, gu, lazy=False, example="", returns="any"):
    def deco(impl):
        REGISTRY[name] = FunctionSpec(
            name, min_args, max_args, impl, category, signature, en, gu, lazy, example, returns
        )
        return impl

    return deco


def _numbers(args) -> list[Decimal]:
    out = []
    for v in flatten(args):
        if v is None:
            continue
        out.append(as_number(v, "aggregate value"))
    return out


def _quantize(value: Decimal, places: int, rounding) -> Decimal:
    if places < -10 or places > 10:
        raise FormulaEvaluationError("Rounding precision must be between -10 and 10")
    if places >= 0:
        return value.quantize(Decimal(1).scaleb(-places), rounding=rounding)
    step = Decimal(1).scaleb(-places)
    return (value / step).quantize(Decimal(1), rounding=rounding) * step


def _to_multiple(value: Decimal, multiple: Decimal, rounding) -> Decimal:
    if multiple <= 0:
        raise FormulaEvaluationError("Multiple must be greater than zero")
    return (value / multiple).quantize(Decimal(1), rounding=rounding) * multiple


# ---------------------------------------------------------------- math ------
@fn(
    "SUM",
    1,
    None,
    category="math",
    signature="SUM(value, ...)",
    returns="number",
    en="Total of all numbers; blanks are ignored. Accepts table columns.",
    gu="બધી સંખ્યાઓનો સરવાળો; ખાલી કિંમતો અવગણાય છે.",
    example="SUM(deductions.amount)",
)
def _sum(ev, args):
    return sum(_numbers(args), Decimal(0))


@fn(
    "AVG",
    1,
    None,
    category="math",
    signature="AVG(value, ...)",
    returns="number",
    en="Average of the numbers; blanks are ignored.",
    gu="સંખ્યાઓની સરેરાશ.",
    example="AVG(marks.total)",
)
def _avg(ev, args):
    nums = _numbers(args)
    if not nums:
        raise FormulaEvaluationError("AVG of no values")
    return sum(nums, Decimal(0)) / Decimal(len(nums))


REGISTRY["AVERAGE"] = REGISTRY["AVG"]


@fn(
    "MIN",
    1,
    None,
    category="math",
    signature="MIN(value, ...)",
    returns="number",
    en="Smallest number.",
    gu="સૌથી નાની સંખ્યા.",
)
def _min(ev, args):
    nums = _numbers(args)
    if not nums:
        raise FormulaEvaluationError("MIN of no values")
    return min(nums)


@fn(
    "MAX",
    1,
    None,
    category="math",
    signature="MAX(value, ...)",
    returns="number",
    en="Largest number.",
    gu="સૌથી મોટી સંખ્યા.",
)
def _max(ev, args):
    nums = _numbers(args)
    if not nums:
        raise FormulaEvaluationError("MAX of no values")
    return max(nums)


@fn(
    "COUNT",
    1,
    None,
    category="math",
    signature="COUNT(value, ...)",
    returns="number",
    en="Number of non-blank values.",
    gu="ખાલી ન હોય તેવી કિંમતોની સંખ્યા.",
)
def _count(ev, args):
    return Decimal(sum(1 for v in flatten(args) if v is not None and v != ""))


@fn("ABS", 1, 1, category="math", signature="ABS(number)", returns="number", en="Absolute value.", gu="નિરપેક્ષ કિંમત.")
def _abs(ev, args):
    return abs(as_number(args[0]))


@fn(
    "ROUND",
    1,
    2,
    category="math",
    signature="ROUND(number, places=0)",
    returns="number",
    en="Round half-up (0.5 goes up) to the given decimal places. Negative places round to tens/hundreds.",
    gu="આપેલા દશાંશ સ્થાન સુધી પૂર્ણાંક (૦.૫ ઉપર).",
    example="ROUND(basic * 0.58, 0)",
)
def _round(ev, args):
    places = as_int(args[1], "places") if len(args) > 1 else 0
    return _quantize(as_number(args[0]), places, ROUND_HALF_UP)


@fn(
    "ROUNDUP",
    1,
    2,
    category="math",
    signature="ROUNDUP(number, places=0)",
    returns="number",
    en="Round away from zero.",
    gu="હંમેશા ઉપર તરફ પૂર્ણાંક.",
)
def _roundup(ev, args):
    places = as_int(args[1], "places") if len(args) > 1 else 0
    return _quantize(as_number(args[0]), places, ROUND_UP)


@fn(
    "ROUNDDOWN",
    1,
    2,
    category="math",
    signature="ROUNDDOWN(number, places=0)",
    returns="number",
    en="Round toward zero (truncate).",
    gu="હંમેશા નીચે તરફ પૂર્ણાંક.",
)
def _rounddown(ev, args):
    places = as_int(args[1], "places") if len(args) > 1 else 0
    return _quantize(as_number(args[0]), places, ROUND_DOWN)


@fn(
    "MROUND",
    2,
    2,
    category="math",
    signature="MROUND(number, multiple)",
    returns="number",
    en="Round half-up to the nearest multiple, e.g. nearest 10 rupees.",
    gu="નજીકના ગુણક સુધી પૂર્ણાંક (દા.ત. નજીકના ૧૦ રૂપિયા).",
    example="MROUND(da_amount, 10)",
)
def _mround(ev, args):
    return _to_multiple(as_number(args[0]), as_number(args[1], "multiple"), ROUND_HALF_UP)


@fn(
    "FLOOR",
    1,
    2,
    category="math",
    signature="FLOOR(number, multiple=1)",
    returns="number",
    en="Round down to a multiple.",
    gu="નીચેના ગુણક સુધી.",
)
def _floor(ev, args):
    m = as_number(args[1], "multiple") if len(args) > 1 else Decimal(1)
    return _to_multiple(as_number(args[0]), m, ROUND_FLOOR)


@fn(
    "CEILING",
    1,
    2,
    category="math",
    signature="CEILING(number, multiple=1)",
    returns="number",
    en="Round up to a multiple.",
    gu="ઉપરના ગુણક સુધી.",
)
def _ceiling(ev, args):
    m = as_number(args[1], "multiple") if len(args) > 1 else Decimal(1)
    return _to_multiple(as_number(args[0]), m, ROUND_CEILING)


@fn(
    "MOD",
    2,
    2,
    category="math",
    signature="MOD(number, divisor)",
    returns="number",
    en="Remainder after division.",
    gu="ભાગાકાર પછીની શેષ.",
)
def _mod(ev, args):
    return ev.binary_op("%", as_number(args[0]), as_number(args[1]), None)


@fn(
    "POWER",
    2,
    2,
    category="math",
    signature="POWER(number, exponent)",
    returns="number",
    en="Number raised to a power.",
    gu="ઘાત.",
)
def _power(ev, args):
    return ev.binary_op("^", as_number(args[0]), as_number(args[1]), None)


@fn(
    "PERCENT",
    2,
    2,
    category="math",
    signature="PERCENT(value, rate)",
    returns="number",
    en="rate percent of value: value × rate ÷ 100.",
    gu="value ના rate ટકા.",
    example="PERCENT(basic_pay, da_rate)",
)
def _percent(ev, args):
    return as_number(args[0]) * as_number(args[1], "rate") / Decimal(100)


# --------------------------------------------------------------- logic ------
@fn(
    "IF",
    2,
    3,
    category="logic",
    signature="IF(condition, value_if_true, value_if_false)",
    lazy=True,
    en="Returns one value when the condition is true and another when false.",
    gu="શરત સાચી હોય તો પ્રથમ કિંમત, નહીંતર બીજી.",
    example='IF(years_of_service >= 10, "Eligible", "Not yet eligible")',
)
def _if(ev: Evaluator, nodes):
    cond = as_bool(ev.eval(nodes[0]), "IF condition", nodes[0].pos)
    if cond:
        return ev.eval(nodes[1])
    return ev.eval(nodes[2]) if len(nodes) > 2 else None


@fn(
    "IFS",
    2,
    None,
    category="logic",
    signature="IFS(cond1, value1, cond2, value2, ..., [default])",
    lazy=True,
    en="First value whose condition is true; an odd final argument is the default.",
    gu="પ્રથમ સાચી શરતની કિંમત.",
    example='IFS(pay_level >= 10, "A", pay_level >= 5, "B", "C")',
)
def _ifs(ev, nodes):
    pairs = len(nodes) // 2
    for i in range(pairs):
        if as_bool(ev.eval(nodes[2 * i]), "IFS condition", nodes[2 * i].pos):
            return ev.eval(nodes[2 * i + 1])
    if len(nodes) % 2 == 1:
        return ev.eval(nodes[-1])
    return None


@fn(
    "AND",
    1,
    None,
    category="logic",
    signature="AND(cond, ...)",
    lazy=True,
    en="True when all conditions are true.",
    gu="બધી શરતો સાચી હોય ત્યારે સાચું.",
)
def _and(ev, nodes):
    return all(as_bool(ev.eval(n), "AND condition", n.pos) for n in nodes)


@fn(
    "OR",
    1,
    None,
    category="logic",
    signature="OR(cond, ...)",
    lazy=True,
    en="True when any condition is true.",
    gu="કોઈ પણ શરત સાચી હોય ત્યારે સાચું.",
)
def _or(ev, nodes):
    return any(as_bool(ev.eval(n), "OR condition", n.pos) for n in nodes)


@fn("NOT", 1, 1, category="logic", signature="NOT(cond)", en="Opposite of a condition.", gu="શરતનું વિરુદ્ધ.")
def _not(ev, args):
    return not as_bool(args[0])


@fn(
    "ISBLANK",
    1,
    1,
    category="logic",
    signature="ISBLANK(value)",
    returns="yes/no",
    en="True when the value is empty.",
    gu="કિંમત ખાલી હોય તો સાચું.",
)
def _isblank(ev, args):
    return args[0] is None or args[0] == "" or args[0] == []


@fn(
    "COALESCE",
    1,
    None,
    category="logic",
    signature="COALESCE(value, fallback, ...)",
    lazy=True,
    en="First non-blank value. Use to default blank fields, e.g. COALESCE(other_allowance, 0).",
    gu="પ્રથમ બિન-ખાલી કિંમત.",
    example="COALESCE(other_allowance, 0)",
)
def _coalesce(ev, nodes):
    for n in nodes:
        v = ev.eval(n)
        if v is not None and v != "":
            return v
    return None


# ---------------------------------------------------------------- text ------
@fn(
    "CONCAT",
    1,
    None,
    category="text",
    signature="CONCAT(value, ...)",
    returns="text",
    en="Joins values as text.",
    gu="કિંમતોને લખાણ તરીકે જોડે છે.",
)
def _concat(ev, args):
    return ev.check_text("".join(to_text(a) for a in args))


@fn(
    "TEXT",
    1,
    2,
    category="text",
    signature="TEXT(value, format)",
    returns="text",
    en='Formats a value. Dates: "DD/MM/YYYY", "YYYY-MM-DD", "DD-MM-YYYY", "MONTH YYYY". Numbers: "0.00", "#,##,##0" (Indian grouping).',
    gu="કિંમતને નિર્ધારિત ફોર્મેટમાં લખાણ બનાવે છે.",
    example='TEXT(retirement_date, "DD/MM/YYYY")',
)
def _text(ev, args):
    value = args[0]
    fmt = str(args[1]) if len(args) > 1 else None
    if fmt is None:
        return to_text(value)
    if isinstance(value, dt.date):
        f = fmt.upper()
        mapping = {
            "DD/MM/YYYY": "%d/%m/%Y",
            "DD-MM-YYYY": "%d-%m-%Y",
            "YYYY-MM-DD": "%Y-%m-%d",
            "DD.MM.YYYY": "%d.%m.%Y",
            "MONTH YYYY": "%B %Y",
            "MM/YYYY": "%m/%Y",
        }
        if f not in mapping:
            raise FormulaEvaluationError(f"Unsupported date format '{fmt}'")
        return value.strftime(mapping[f])
    if isinstance(value, Decimal):
        if fmt == "#,##,##0" or fmt == "#,##,##0.00":
            places = 2 if fmt.endswith(".00") else 0
            return indian_grouping(_quantize(value, places, ROUND_HALF_UP), places)
        if set(fmt) <= {"0", "."}:
            places = len(fmt.split(".")[1]) if "." in fmt else 0
            return format(_quantize(value, places, ROUND_HALF_UP), "f")
        raise FormulaEvaluationError(f"Unsupported number format '{fmt}'")
    return to_text(value)


def indian_grouping(value: Decimal, places: int = 0) -> str:
    """12345678.5 -> 1,23,45,678.50"""
    neg = value < 0
    s = format(abs(value), f".{places}f")
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    return ("-" if neg else "") + whole + ("." + frac if frac else "")


@fn("LEN", 1, 1, category="text", signature="LEN(text)", returns="number", en="Length of text.", gu="લખાણની લંબાઈ.")
def _len(ev, args):
    return Decimal(len(to_text(args[0])))


@fn("UPPER", 1, 1, category="text", signature="UPPER(text)", returns="text", en="Upper case.", gu="મોટા અક્ષર.")
def _upper(ev, args):
    return to_text(args[0]).upper()


@fn(
    "TRIM",
    1,
    1,
    category="text",
    signature="TRIM(text)",
    returns="text",
    en="Removes extra spaces.",
    gu="વધારાની જગ્યા દૂર કરે છે.",
)
def _trim(ev, args):
    return " ".join(to_text(args[0]).split())


# ---------------------------------------------------------------- dates -----
@fn(
    "TODAY",
    0,
    0,
    category="date",
    signature="TODAY()",
    returns="date",
    en="Calculation date (today, or the 'as of' date chosen for the calculation).",
    gu="ગણતરીની તારીખ (આજે અથવા પસંદ કરેલી તારીખ).",
)
def _today(ev, args):
    return ev.today


@fn(
    "DATE",
    3,
    3,
    category="date",
    signature="DATE(year, month, day)",
    returns="date",
    en="Builds a date.",
    gu="તારીખ બનાવે છે.",
    example="DATE(2026, 4, 1)",
)
def _date(ev, args):
    try:
        return dt.date(as_int(args[0], "year"), as_int(args[1], "month"), as_int(args[2], "day"))
    except ValueError as exc:
        raise FormulaEvaluationError(f"Invalid date: {exc}") from exc


@fn("YEAR", 1, 1, category="date", signature="YEAR(date)", returns="number", en="Year of a date.", gu="તારીખનું વર્ષ.")
def _year(ev, args):
    return Decimal(as_date(args[0]).year)


@fn("MONTH", 1, 1, category="date", signature="MONTH(date)", returns="number", en="Month (1-12).", gu="મહિનો (૧-૧૨).")
def _month(ev, args):
    return Decimal(as_date(args[0]).month)


@fn("DAY", 1, 1, category="date", signature="DAY(date)", returns="number", en="Day of month.", gu="મહિનાનો દિવસ.")
def _day(ev, args):
    return Decimal(as_date(args[0]).day)


@fn(
    "DATEDIFF",
    2,
    2,
    category="date",
    signature="DATEDIFF(start_date, end_date)",
    returns="number",
    en="Days from start to end (end − start).",
    gu="શરૂઆતથી અંત સુધીના દિવસો.",
    example="DATEDIFF(joining_date, TODAY())",
)
def _datediff(ev, args):
    return Decimal((as_date(args[1], "end date") - as_date(args[0], "start date")).days)


REGISTRY["DAYS_BETWEEN"] = REGISTRY["DATEDIFF"]


@fn(
    "YEARS_BETWEEN",
    2,
    2,
    category="date",
    signature="YEARS_BETWEEN(start_date, end_date)",
    returns="number",
    en="Completed years between two dates.",
    gu="બે તારીખ વચ્ચે પૂર્ણ થયેલા વર્ષો.",
    example="YEARS_BETWEEN(employee.appointment_date, TODAY())",
)
def _years_between(ev, args):
    return Decimal(dates.completed_years(as_date(args[0], "start date"), as_date(args[1], "end date")))


@fn(
    "MONTHS_BETWEEN",
    2,
    2,
    category="date",
    signature="MONTHS_BETWEEN(start_date, end_date)",
    returns="number",
    en="Completed months between two dates.",
    gu="બે તારીખ વચ્ચે પૂર્ણ થયેલા માસ.",
)
def _months_between(ev, args):
    return Decimal(dates.completed_months(as_date(args[0], "start date"), as_date(args[1], "end date")))


def _period(args):
    inclusive = as_bool(args[2], "inclusive") if len(args) > 2 else False
    try:
        return dates.period_between(as_date(args[0], "start date"), as_date(args[1], "end date"), inclusive)
    except ValueError as exc:
        raise FormulaEvaluationError(str(exc)) from exc


@fn(
    "SERVICE_PERIOD",
    2,
    4,
    category="date",
    signature='SERVICE_PERIOD(start, end, inclusive=FALSE, lang="en")',
    returns="text",
    en="Service length as 'X years, Y months, Z days'. inclusive=TRUE counts both end dates.",
    gu="સેવા સમયગાળો 'X વર્ષ, Y માસ, Z દિવસ' તરીકે.",
    example='SERVICE_PERIOD(joining_date, retirement_date, TRUE, "gu")',
)
def _service_period(ev, args):
    lang = str(args[3]) if len(args) > 3 else "en"
    return _period(args).text(lang)


@fn(
    "PERIOD_YEARS",
    2,
    3,
    category="date",
    signature="PERIOD_YEARS(start, end, inclusive=FALSE)",
    returns="number",
    en="Years part of the Y/M/D period.",
    gu="સમયગાળાના વર્ષ.",
)
def _period_years(ev, args):
    return Decimal(_period(args).years)


@fn(
    "PERIOD_MONTHS",
    2,
    3,
    category="date",
    signature="PERIOD_MONTHS(start, end, inclusive=FALSE)",
    returns="number",
    en="Months part (0-11) of the Y/M/D period.",
    gu="સમયગાળાના માસ (૦-૧૧).",
)
def _period_months(ev, args):
    return Decimal(_period(args).months)


@fn(
    "PERIOD_DAYS",
    2,
    3,
    category="date",
    signature="PERIOD_DAYS(start, end, inclusive=FALSE)",
    returns="number",
    en="Days part of the Y/M/D period.",
    gu="સમયગાળાના દિવસ.",
)
def _period_days(ev, args):
    return Decimal(_period(args).days)


@fn(
    "AGE",
    1,
    2,
    category="date",
    signature="AGE(date_of_birth, as_of=TODAY())",
    returns="number",
    en="Age in completed years.",
    gu="પૂર્ણ વર્ષમાં ઉંમર.",
    example="AGE(employee.date_of_birth)",
)
def _age(ev, args):
    as_of = as_date(args[1], "as-of date") if len(args) > 1 else ev.today
    return Decimal(dates.completed_years(as_date(args[0], "date of birth"), as_of))


def _date_shift(args, fn_):
    try:
        return fn_(as_date(args[0]), as_int(args[1], "amount"))
    except (ValueError, OverflowError) as exc:
        raise FormulaEvaluationError(f"Date out of range: {exc}") from exc


@fn(
    "ADD_DAYS",
    2,
    2,
    category="date",
    signature="ADD_DAYS(date, days)",
    returns="date",
    en="Date plus (or minus) days.",
    gu="તારીખમાં દિવસ ઉમેરો/બાદ કરો.",
)
def _add_days(ev, args):
    return _date_shift(args, lambda d, n: d + dt.timedelta(days=n))


@fn(
    "ADD_MONTHS",
    2,
    2,
    category="date",
    signature="ADD_MONTHS(date, months)",
    returns="date",
    en="Date plus months (clamped to month end).",
    gu="તારીખમાં માસ ઉમેરો.",
)
def _add_months(ev, args):
    return _date_shift(args, dates.add_months)


@fn(
    "ADD_YEARS",
    2,
    2,
    category="date",
    signature="ADD_YEARS(date, years)",
    returns="date",
    en="Date plus years (29 Feb → 28 Feb in non-leap years).",
    gu="તારીખમાં વર્ષ ઉમેરો.",
)
def _add_years(ev, args):
    return _date_shift(args, dates.add_years)


@fn(
    "EOMONTH",
    1,
    2,
    category="date",
    signature="EOMONTH(date, months=0)",
    returns="date",
    en="Last day of the month, optionally months later/earlier.",
    gu="મહિનાનો છેલ્લો દિવસ.",
)
def _eomonth(ev, args):
    n = as_int(args[1], "months") if len(args) > 1 else 0
    return _date_shift([args[0], Decimal(n)], dates.eomonth)


@fn(
    "IS_LEAP_YEAR",
    1,
    1,
    category="date",
    signature="IS_LEAP_YEAR(date_or_year)",
    returns="yes/no",
    en="True for a leap year.",
    gu="લીપ વર્ષ હોય તો સાચું.",
)
def _is_leap(ev, args):
    v = args[0]
    year = as_date(v).year if not isinstance(v, Decimal) else as_int(v, "year")
    return dates.is_leap_year(year)


@fn(
    "FINANCIAL_YEAR",
    1,
    1,
    category="date",
    signature="FINANCIAL_YEAR(date)",
    returns="text",
    en="Indian financial year label (April–March), e.g. 2026-27.",
    gu="નાણાકીય વર્ષ (એપ્રિલ–માર્ચ).",
)
def _fy(ev, args):
    return dates.financial_year_label(as_date(args[0]))


@fn(
    "FY_START",
    1,
    1,
    category="date",
    signature="FY_START(date)",
    returns="date",
    en="1 April of the financial year.",
    gu="નાણાકીય વર્ષની શરૂઆત.",
)
def _fy_start(ev, args):
    return dates.financial_year_start(as_date(args[0]))


@fn(
    "FY_END",
    1,
    1,
    category="date",
    signature="FY_END(date)",
    returns="date",
    en="31 March of the financial year.",
    gu="નાણાકીય વર્ષનો અંત.",
)
def _fy_end(ev, args):
    return dates.financial_year_end(as_date(args[0]))


@fn(
    "RETIREMENT_DATE",
    2,
    3,
    category="date",
    signature='RETIREMENT_DATE(date_of_birth, age, rule="MONTH_END")',
    returns="date",
    en="Superannuation date. Rules: MONTH_END (last day of the month the age is reached; born on the 1st → previous month end), BIRTHDAY (day before), EXACT. Choose the rule your scheme prescribes.",
    gu="નિવૃત્તિ તારીખ. નિયમ: MONTH_END, BIRTHDAY, EXACT — આપની યોજના મુજબ પસંદ કરો.",
    example='RETIREMENT_DATE(employee.date_of_birth, 58, "MONTH_END")',
)
def _retirement(ev, args):
    rule = str(args[2]) if len(args) > 2 else "MONTH_END"
    try:
        return dates.retirement_date(as_date(args[0], "date of birth"), as_int(args[1], "age"), rule)
    except ValueError as exc:
        raise FormulaEvaluationError(str(exc)) from exc


# ------------------------------------------------------------ references ----
@fn(
    "LOOKUP",
    2,
    2,
    category="reference",
    signature='LOOKUP("entity", "field")',
    en="Value of a field of the record linked to this form (e.g. the selected employee or school).",
    gu="આ ફોર્મ સાથે જોડાયેલ રેકોર્ડનું ક્ષેત્ર.",
    example='LOOKUP("school", "udise_code")',
)
def _lookup(ev, args):
    return ev.resolve_reference(str(args[0]), None, str(args[1]))


@fn(
    "REFERENCE",
    3,
    3,
    category="reference",
    signature='REFERENCE("entity", id, "field")',
    en="Field of another record you are permitted to read.",
    gu="બીજા રેકોર્ડનું ક્ષેત્ર (પરવાનગી મુજબ).",
    example='REFERENCE("employee", headmaster_id, "name_en")',
)
def _reference(ev, args):
    if args[1] is None:
        return None
    return ev.resolve_reference(str(args[0]), to_text(args[1]), str(args[2]))


def describe_functions() -> list[dict]:
    out = []
    for name, spec in sorted(REGISTRY.items()):
        out.append(
            {
                "name": name,
                "alias_of": spec.name if spec.name != name else None,
                "category": spec.category,
                "signature": spec.signature,
                "returns": spec.returns,
                "description_en": spec.description_en,
                "description_gu": spec.description_gu,
                "example": spec.example,
                "min_args": spec.min_args,
                "max_args": spec.max_args,
            }
        )
    return out
