"""Compute salary bills, arrear differences and increments from a salary pack."""

from __future__ import annotations

import calendar
import datetime as dt
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from app.forms.engine import analyze_form, compute_form, to_jsonable

from .pack import ENGINE_FIELDS, HEAD_KINDS, MANUAL_PREFIX, TOTALS, SalaryPackDefinition, normalize_level, to_form

NOTICE_EN = (
    "Calculated with the salary pack shown, for preparing the pay bill. These figures are not "
    "an approval of pay; check them against the service book and the current GRs before payment."
)
NOTICE_GU = (
    "દર્શાવેલ પગાર-નિયમ સંગ્રહ મુજબ પગાર બિલ તૈયાર કરવા ગણેલ. આ આંકડા પગારની મંજૂરી નથી; "
    "ચુકવણી પહેલાં સેવાપોથી અને વર્તમાન ઠરાવો સાથે ચકાસો."
)
ZERO = Decimal(0)


@dataclass
class BillResult:
    values: dict
    heads: dict  # head key -> amount (str)
    totals: dict  # gross, total_deductions, net, employer_total (str)
    errors: dict
    trace: list
    analysis_errors: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and not self.analysis_errors

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "values": self.values,
            "heads": self.heads,
            "totals": self.totals,
            "errors": self.errors,
            "analysis_errors": self.analysis_errors,
        }


def dec(v) -> Decimal | None:
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v).replace(",", ""))
    except InvalidOperation:
        return None


def fmt(d: Decimal | None) -> str | None:
    if d is None:
        return None
    s = format(d, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def analyze_pack(pack: SalaryPackDefinition, custom_master: dict | None = None) -> list[dict]:
    return analyze_form(to_form(pack), {**ENGINE_FIELDS, **(custom_master or {})}).errors


def input_keys(pack: SalaryPackDefinition) -> set[str]:
    """Keys a user may enter per employee per month: pack inputs and manual heads."""
    return {i.key for i in pack.inputs} | {h.key for h in pack.heads if h.manual}


def compute_bill(
    pack: SalaryPackDefinition,
    master: dict,
    inputs: dict | None = None,
    overrides: dict | None = None,
    *,
    resolver=None,
    custom_master: dict | None = None,
) -> BillResult:
    overrides = {k: v for k, v in (overrides or {}).items() if pack.head(k) is not None}
    form = to_form(pack, overrides)
    analysis = analyze_form(form, {**ENGINE_FIELDS, **(custom_master or {})})
    if not analysis.ok:
        return BillResult({}, {}, {}, {}, [], analysis.errors)
    values: dict = {}
    plain = {i.key for i in pack.inputs}
    for k, v in (inputs or {}).items():
        if k in plain:
            values[k] = v
        elif (h := pack.head(k)) is not None and h.manual:
            values[f"{MANUAL_PREFIX}{k}"] = v
    for k, o in overrides.items():
        values[k] = o.get("value")
    res = compute_form(form, values, master, resolver=resolver, analysis=analysis)
    trace = [*res.trace]
    for t in trace:
        if t.get("field") in overrides:
            t["override"] = True
    for k, o in overrides.items():
        trace.append({"field": k, "override": True, "result": o.get("value"), "reason": o.get("reason")})
    vals = to_jsonable(res.values)
    heads = {h.key: vals.get(h.key) for h in pack.heads}
    totals = {k: vals.get(k) for k in TOTALS}
    return BillResult(vals, heads, totals, dict(res.errors), trace)


# --------------------------------------------------------------- context
def days_in_month(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def month_bounds(year: int, month: int) -> tuple[dt.date, dt.date]:
    return dt.date(year, month, 1), dt.date(year, month, days_in_month(year, month))


def level_number(level: str | None) -> Decimal | None:
    m = re.match(r"\d+", normalize_level(level) or "")
    return Decimal(m.group()) if m else None


def find_cell(pack: SalaryPackDefinition, level: str | None, basic: Decimal | None) -> int | None:
    lv = pack.pay_matrix.level(level)
    if lv is None or basic is None:
        return None
    for i, c in enumerate(lv.cells, start=1):
        if c == basic:
            return i
    return None


def pay_context(pack: SalaryPackDefinition, emp: dict) -> dict:
    basic = dec(emp.get("basic_pay"))
    cell = find_cell(pack, emp.get("pay_level"), basic)
    scheme = (emp.get("pension_scheme") or "").strip().upper() or None
    return {
        "basic": basic,
        "level": level_number(emp.get("pay_level")),
        "cell": Decimal(cell) if cell else None,
        "scheme": scheme,
    }


def run_context(year: int, month: int, city_class: str) -> dict:
    return {
        "year": Decimal(year),
        "month": Decimal(month),
        "days_in_month": Decimal(days_in_month(year, month)),
        "city_class": city_class,
    }


def overlap_days(a_from: dt.date, a_to: dt.date, b_from: dt.date, b_to: dt.date) -> int:
    start, end = max(a_from, b_from), min(a_to, b_to)
    return (end - start).days + 1 if end >= start else 0


def typed_master(snapshot: dict) -> dict:
    """Rebuild a stored (JSON) master snapshot with numbers as Decimal again."""
    out = {ns: dict(v) for ns, v in (snapshot or {}).items() if isinstance(v, dict)}
    for path, t in ENGINE_FIELDS.items():
        ns, _, key = path.partition(".")
        if ns in out and t in ("number", "currency") and key in out[ns]:
            out[ns][key] = dec(out[ns][key])
    return out


# --------------------------------------------------------------- increments
@dataclass
class IncrementProposal:
    eligible: bool
    reason: str | None = None
    level: str | None = None
    cell_before: int | None = None
    cell_after: int | None = None
    pay_before: Decimal | None = None
    pay_after: Decimal | None = None


def months_between(start: dt.date, end: dt.date) -> int:
    """Completed months from start up to (not including) end."""
    m = (end.year - start.year) * 12 + end.month - start.month
    if end.day < start.day:
        m -= 1
    return m


def increment_date(pack: SalaryPackDefinition, year: int) -> dt.date:
    mm, dd = pack.increment.date.split("-")
    return dt.date(year, int(mm), int(dd))


def propose_increment(pack: SalaryPackDefinition, emp: dict, on: dt.date) -> IncrementProposal:
    """Next cell in the same level of the pay matrix, if the employee is eligible on ``on``."""
    basic = dec(emp.get("basic_pay"))
    level = emp.get("pay_level")
    lv = pack.pay_matrix.level(level)
    p = IncrementProposal(False, level=level, pay_before=basic)
    if basic is None or lv is None:
        p.reason = "no_pay_level" if lv is None else "no_basic_pay"
        return p
    cell = find_cell(pack, level, basic)
    if cell is None:
        p.reason = "basic_not_in_matrix"
        return p
    p.cell_before = cell
    start = _date(emp.get("joining_date")) or _date(emp.get("appointment_date"))
    if start is None:
        p.reason = "no_joining_date"
        return p
    if start >= on or months_between(start, on) < pack.increment.min_months_service:
        p.reason = "service_too_short"
        return p
    if cell >= len(lv.cells):
        p.reason = "top_of_level"
        return p
    p.eligible = True
    p.cell_after = cell + 1
    p.pay_after = lv.cells[cell]
    return p


@dataclass
class FixationProposal:
    ok: bool
    reason: str | None = None
    level_before: str | None = None
    cell_before: int | None = None
    pay_before: Decimal | None = None
    notional_cell: int | None = None
    notional_pay: Decimal | None = None
    level_after: str | None = None
    cell_after: int | None = None
    pay_after: Decimal | None = None
    steps: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "reason": self.reason,
            "level_before": self.level_before,
            "cell_before": self.cell_before,
            "pay_before": fmt(self.pay_before),
            "notional_cell": self.notional_cell,
            "notional_pay": fmt(self.notional_pay),
            "level_after": self.level_after,
            "cell_after": self.cell_after,
            "pay_after": fmt(self.pay_after),
            "steps": self.steps,
        }


def propose_fixation(pack: SalaryPackDefinition, emp: dict, new_level: str | None) -> FixationProposal:
    """Pay on promotion per the pack's ``pay_fixation`` rule (see PayFixationConfig)."""
    rule = pack.pay_fixation
    basic = dec(emp.get("basic_pay"))
    cur = pack.pay_matrix.level(emp.get("pay_level"))
    new = pack.pay_matrix.level(new_level)
    p = FixationProposal(False, level_before=emp.get("pay_level"), pay_before=basic, level_after=new_level)
    if cur is None:
        p.reason = "no_pay_level"
        return p
    if new is None:
        p.reason = "unknown_new_level"
        return p
    if normalize_level(cur.key) == normalize_level(new.key):
        p.reason = "same_level"
        return p
    if basic is None:
        p.reason = "no_basic_pay"
        return p
    cell = find_cell(pack, cur.key, basic)
    if cell is None:
        p.reason = "basic_not_in_matrix"
        return p
    p.level_before, p.level_after, p.cell_before = cur.key, new.key, cell
    p.steps.append({"step": "current", "level": cur.key, "cell": cell, "pay": fmt(basic)})
    target = cell + rule.notional_increments
    if target > len(cur.cells):
        if rule.at_top_of_level == "refuse":
            p.reason = "top_of_level"
            return p
        target = len(cur.cells)
    p.notional_cell, p.notional_pay = target, cur.cells[target - 1]
    p.steps.append(
        {
            "step": "notional_increment",
            "increments": rule.notional_increments,
            "level": cur.key,
            "cell": target,
            "pay": fmt(p.notional_pay),
        }
    )
    for i, c in enumerate(new.cells, start=1):
        if c > p.notional_pay or (rule.placement == "equal_or_next_higher" and c == p.notional_pay):
            p.cell_after, p.pay_after = i, c
            break
    if p.pay_after is None:
        p.reason = "beyond_new_level"
        return p
    p.steps.append(
        {"step": "placement", "rule": rule.placement, "level": new.key, "cell": p.cell_after, "pay": fmt(p.pay_after)}
    )
    p.ok = True
    return p


def _date(v) -> dt.date | None:
    if isinstance(v, dt.date):
        return v
    if isinstance(v, str) and v:
        try:
            return dt.date.fromisoformat(v[:10])
        except ValueError:
            return None
    return None


# --------------------------------------------------------------- arrears
def head_difference(pack: SalaryPackDefinition, drawn: dict, due: dict) -> dict:
    """Head-wise due − drawn for the heads of ``pack`` (missing amounts count as zero)."""
    out = {}
    for h in pack.heads:
        d = (dec(due.get(h.key)) or ZERO) - (dec(drawn.get(h.key)) or ZERO)
        out[h.key] = fmt(d)
    return out


def totals_from_heads(pack: SalaryPackDefinition, heads: dict) -> dict:
    sums = {k: sum((dec(heads.get(h.key)) or ZERO for h in pack.heads_of(k)), ZERO) for k in HEAD_KINDS}
    return {
        "gross": fmt(sums["earning"]),
        "total_deductions": fmt(sums["deduction"]),
        "net": fmt(sums["earning"] - sums["deduction"]),
        "employer_total": fmt(sums["employer"]),
    }
