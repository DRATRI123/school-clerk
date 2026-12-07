"""Calendar arithmetic used by the formula engine and by service/pension modules.

Conventions are documented explicitly because government rules vary.  Callers
that need a different convention must say so (e.g. the ``inclusive`` flag),
nothing here silently assumes a State rule.
"""

from __future__ import annotations

import calendar
import datetime as dt
from dataclasses import dataclass


def is_leap_year(year: int) -> bool:
    return calendar.isleap(year)


def month_end(d: dt.date) -> dt.date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def add_months(d: dt.date, months: int) -> dt.date:
    """Add months, clamping to month end (31 Jan + 1 month = 28/29 Feb)."""
    total = d.year * 12 + (d.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    if not 1 <= year <= 9999:
        raise ValueError("date out of range")
    last = calendar.monthrange(year, month)[1]
    return dt.date(year, month, min(d.day, last))


def add_years(d: dt.date, years: int) -> dt.date:
    return add_months(d, years * 12)


def eomonth(d: dt.date, months: int = 0) -> dt.date:
    return month_end(add_months(d.replace(day=1), months))


def completed_months(start: dt.date, end: dt.date) -> int:
    """Whole calendar months completed from ``start`` to ``end``.

    31 Jan → 28 Feb counts as one completed month (end is month-end and the
    start day does not exist in that month).
    """
    if end < start:
        return -completed_months(end, start)
    months = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day and not (end == month_end(end) and start.day > end.day):
        months -= 1
    return months


def completed_years(start: dt.date, end: dt.date) -> int:
    if end < start:
        return -completed_years(end, start)
    return completed_months(start, end) // 12


@dataclass(frozen=True)
class Period:
    years: int
    months: int
    days: int

    def text(self, lang: str = "en") -> str:
        if lang == "gu":
            return f"{self.years} વર્ષ, {self.months} માસ, {self.days} દિવસ"
        return f"{self.years} years, {self.months} months, {self.days} days"

    @property
    def total_months(self) -> int:
        return self.years * 12 + self.months


def period_between(start: dt.date, end: dt.date, inclusive: bool = False) -> Period:
    """Years/months/days between two dates.

    ``inclusive=True`` counts both the start and end day (common when
    counting service from joining date to retirement date).
    """
    if end < start:
        raise ValueError("end date is before start date")
    if inclusive:
        end = end + dt.timedelta(days=1)
    months = completed_months(start, end)
    anchor = add_months(start, months)
    days = (end - anchor).days
    if days < 0:  # pragma: no cover - guarded by completed_months
        months -= 1
        anchor = add_months(start, months)
        days = (end - anchor).days
    return Period(months // 12, months % 12, days)


def financial_year_start(d: dt.date, start_month: int = 4) -> dt.date:
    year = d.year if d.month >= start_month else d.year - 1
    return dt.date(year, start_month, 1)


def financial_year_end(d: dt.date, start_month: int = 4) -> dt.date:
    return add_months(financial_year_start(d, start_month), 12) - dt.timedelta(days=1)


def financial_year_label(d: dt.date, start_month: int = 4) -> str:
    s = financial_year_start(d, start_month)
    if start_month == 1:
        return str(s.year)
    return f"{s.year}-{str(s.year + 1)[-2:]}"


def retirement_date(dob: dt.date, age: int, rule: str = "MONTH_END") -> dt.date:
    """Superannuation date for a given retirement age.

    Rules (choose per scheme in the pension rule configuration):
      MONTH_END – afternoon of the last day of the month in which the age is
                  attained; an employee born on the 1st of a month retires on
                  the last day of the preceding month.
      BIRTHDAY  – the day before the birthday on which the age is attained.
      EXACT     – the birthday itself.
    """
    rule = rule.upper()
    birthday = add_years(dob, age)
    if rule == "MONTH_END":
        if dob.day == 1:
            return birthday.replace(day=1) - dt.timedelta(days=1)
        return month_end(birthday)
    if rule == "BIRTHDAY":
        return birthday - dt.timedelta(days=1)
    if rule == "EXACT":
        return birthday
    raise ValueError(f"unknown retirement rule '{rule}'")
