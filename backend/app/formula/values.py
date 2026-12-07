"""Value model and coercion helpers for the formula engine.

Runtime value types:
    Decimal  – all numbers (never float, so money is exact)
    str      – text
    bool     – logical
    date     – calendar dates (datetime is truncated to date)
    None     – blank
    list     – column of a repeating table, used by aggregates
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from .errors import FormulaTypeError

TYPE_NAMES = {
    Decimal: "number",
    str: "text",
    bool: "yes/no",
    dt.date: "date",
    type(None): "blank",
    list: "list",
}


def type_name(v: object) -> str:
    if isinstance(v, bool):
        return "yes/no"
    if isinstance(v, dt.date):
        return "date"
    return TYPE_NAMES.get(type(v), type(v).__name__)


def normalize(v: object) -> object:
    """Convert host values supplied in the evaluation context to runtime values."""
    if v is None or isinstance(v, (Decimal, str)):
        return v
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, float):
        # str() avoids binary artefacts: 0.1 -> Decimal("0.1"), not 0.1000000000000000055…
        return Decimal(str(v))
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, (list, tuple)):
        return [normalize(x) for x in v]
    return v


def as_number(v: object, what: str = "value", pos: int | None = None) -> Decimal:
    if isinstance(v, bool) or not isinstance(v, Decimal):
        if v is None:
            raise FormulaTypeError(f"{what} is blank; a number is required", pos, code="blank_value")
        raise FormulaTypeError(f"{what} must be a number, got {type_name(v)}", pos)
    return v


def as_date(v: object, what: str = "value", pos: int | None = None) -> dt.date:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, str):
        parsed = parse_date_text(v)
        if parsed is not None:
            return parsed
    if v is None:
        raise FormulaTypeError(f"{what} is blank; a date is required", pos, code="blank_value")
    raise FormulaTypeError(f"{what} must be a date, got {type_name(v)}", pos)


def as_bool(v: object, what: str = "condition", pos: int | None = None) -> bool:
    if isinstance(v, bool):
        return v
    if v is None:
        return False
    raise FormulaTypeError(f"{what} must be yes/no, got {type_name(v)}", pos)


def as_int(v: object, what: str, pos: int | None = None) -> int:
    n = as_number(v, what, pos)
    if n != n.to_integral_value():
        raise FormulaTypeError(f"{what} must be a whole number", pos)
    return int(n)


def parse_date_text(s: str) -> dt.date | None:
    """Accept ISO (2026-04-01) and Indian (01/04/2026, 01-04-2026) formats."""
    s = s.strip()
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        pass
    for sep in ("/", "-", "."):
        parts = s.split(sep)
        if len(parts) == 3 and all(p.isdigit() for p in parts) and len(parts[2]) == 4:
            try:
                return dt.date(int(parts[2]), int(parts[1]), int(parts[0]))
            except ValueError:
                return None
    return None


def to_text(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, Decimal):
        if v == v.to_integral_value():
            return str(v.quantize(Decimal(1)))
        return format(v.normalize(), "f")
    if isinstance(v, dt.date):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, list):
        return ", ".join(to_text(x) for x in v)
    return str(v)


def flatten(args) -> list:
    out: list = []
    for a in args:
        if isinstance(a, list):
            out.extend(flatten(a))
        else:
            out.append(a)
    return out
