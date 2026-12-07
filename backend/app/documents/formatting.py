"""Value formatting shared by DOCX, XLSX and PDF output (Indian conventions)."""

from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal

from app.formula.functions import indian_grouping
from app.formula.values import parse_date_text, to_text

GU_DIGITS = str.maketrans("0123456789", "૦૧૨૩૪૫૬૭૮૯")

_ONES = [
    "",
    "One",
    "Two",
    "Three",
    "Four",
    "Five",
    "Six",
    "Seven",
    "Eight",
    "Nine",
    "Ten",
    "Eleven",
    "Twelve",
    "Thirteen",
    "Fourteen",
    "Fifteen",
    "Sixteen",
    "Seventeen",
    "Eighteen",
    "Nineteen",
]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _two(n: int) -> str:
    if n < 20:
        return _ONES[n]
    return _TENS[n // 10] + ("-" + _ONES[n % 10] if n % 10 else "")


def _three(n: int) -> str:
    h, r = divmod(n, 100)
    parts = []
    if h:
        parts.append(_ONES[h] + " Hundred")
    if r:
        parts.append(_two(r))
    return " ".join(parts)


def number_in_words(n: int) -> str:
    """Indian numbering: 12,34,567 -> Twelve Lakh Thirty-Four Thousand Five Hundred Sixty-Seven."""
    if n == 0:
        return "Zero"
    if n < 0:
        return "Minus " + number_in_words(-n)
    parts = []
    crore, n = divmod(n, 10_000_000)
    lakh, n = divmod(n, 100_000)
    thousand, n = divmod(n, 1000)
    if crore:
        parts.append(number_in_words(crore) + " Crore")
    if lakh:
        parts.append(_two(lakh) + " Lakh")
    if thousand:
        parts.append(_two(thousand) + " Thousand")
    if n:
        parts.append(_three(n))
    return " ".join(parts)


def rupees_in_words(amount) -> str:
    amt = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    rupees = int(amt)
    paise = int((amt - rupees) * 100)
    text = "Rupees " + number_in_words(rupees)
    if paise:
        text += " and " + number_in_words(paise) + " Paise"
    return text + " Only"


def as_decimal(v) -> Decimal | None:
    if v is None or v == "":
        return None
    if isinstance(v, Decimal):
        return v
    try:
        return Decimal(str(v).replace(",", ""))
    except ArithmeticError:
        return None


def as_date(v) -> dt.date | None:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, str):
        return parse_date_text(v[:10])
    return None


def apply_filter(value, name: str) -> str:
    name = name.strip().lower()
    if name == "date":
        d = as_date(value)
        return d.strftime("%d/%m/%Y") if d else to_text(value)
    if name == "money":
        d = as_decimal(value)
        return indian_grouping(d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), 2) if d is not None else ""
    if name == "amount":
        d = as_decimal(value)
        return indian_grouping(d.quantize(Decimal(1), rounding=ROUND_HALF_UP), 0) if d is not None else ""
    if name == "words":
        d = as_decimal(value)
        return rupees_in_words(d) if d is not None else ""
    if name == "upper":
        return to_text(value).upper()
    if name == "gu_digits":
        return to_text(value).translate(GU_DIGITS)
    raise ValueError(f"unknown filter '{name}'")


def display(value) -> str:
    if isinstance(value, (dt.date, dt.datetime)):
        return as_date(value).strftime("%d/%m/%Y")
    if isinstance(value, float):
        value = Decimal(str(value))
    return to_text(value)


def resolve(context: dict, path: str):
    """Dotted lookup; returns (found, value)."""
    cur = context
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False, None
    return True, cur
