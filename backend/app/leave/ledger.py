"""Leave ledger: balances are replayed from rules, openings, adjustments and
approved leave, so the register is always consistent with the policy in force.

Nothing is credited by a background job; credits are derived from the policy's
credit dates. Order of events on one day: lapse, credit, opening, adjustment, debit.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.formula.values import to_text

from .policy import LeaveType, PolicyDefinition

ORDER = {"lapse": 0, "credit": 1, "opening": 2, "adjustment": 3, "debit": 4}
ZERO = Decimal(0)


@dataclass
class Txn:
    date: dt.date
    kind: str  # opening, adjustment, debit (input) — credit, lapse are generated
    days: Decimal
    note: str = ""
    ref: str | None = None


def count_days(t: LeaveType, start: dt.date, end: dt.date) -> Decimal:
    if end < start:
        raise ValueError("to date is before from date")
    n = (end - start).days + 1
    if t.count == "exclude_sundays":
        n -= sum(1 for i in range(n) if (start + dt.timedelta(days=i)).weekday() == 6)
    return Decimal(n)


def _credit_dates(t: LeaveType, start: dt.date, end: dt.date) -> list[dt.date]:
    out = []
    for year in range(start.year, end.year + 1):
        for md in t.credit.on:
            mm, dd = (int(x) for x in md.split("-"))
            d = dt.date(year, mm, dd)
            if start <= d <= end:
                out.append(d)
    return sorted(out)


def _months_between(a: dt.date, b: dt.date) -> int:
    """Completed months from a up to (not including) b."""
    m = (b.year - a.year) * 12 + b.month - a.month
    if b.day < a.day:
        m -= 1
    return max(m, 0)


def _overlap_days(a1, a2, b1, b2) -> int:
    lo, hi = max(a1, b1), min(a2, b2)
    return (hi - lo).days + 1 if hi >= lo else 0


def ledger(
    policy: PolicyDefinition,
    type_key: str,
    *,
    service_start: dt.date | None,
    as_of: dt.date,
    txns: list[Txn],
    reducing_leave: list[tuple[dt.date, dt.date, Decimal]] = (),
) -> list[dict]:
    """Replay one balance type. ``txns`` are openings, adjustments and debits for
    this balance (including debits of types that draw on it, already multiplied by
    their debit factor). ``reducing_leave`` are (from, to, days) of leave that
    reduces the next credit (e.g. EOL)."""
    t = policy.type(type_key)
    openings = [x.date for x in txns if x.kind == "opening"]
    start = min([d for d in [service_start, *openings] if d is not None], default=None)
    events: list[Txn] = [x for x in txns if x.date <= as_of]

    if t.keeps_balance and start is not None:
        dates = _credit_dates(t, start, as_of)
        all_dates = _credit_dates(t, start - dt.timedelta(days=400), as_of + dt.timedelta(days=400))
        period_months = 12 // max(len(t.credit.on), 1)
        # first (pro-rata) credit when service starts between credit dates, unless an opening covers it
        if t.credit.prorate_on_joining and service_start and service_start not in all_dates:
            if not any(o <= service_start for o in openings):
                nxt = next((d for d in all_dates if d > service_start), None)
                if nxt and service_start <= as_of:
                    months = _months_between(service_start, nxt)
                    amt = (t.credit.days * months / period_months).quantize(Decimal(1), ROUND_HALF_UP)
                    events.append(Txn(service_start, "credit", amt, f"pro-rata {months} months"))
        for d in dates:
            amt = t.credit.days
            note = ""
            if t.credit.reduce_by_fraction and reducing_leave:
                prev = max((x for x in all_dates if x < d), default=d - dt.timedelta(days=period_months * 30))
                taken = sum(
                    (Decimal(_overlap_days(f, to, prev, d - dt.timedelta(days=1))) for f, to, _ in reducing_leave),
                    ZERO,
                )
                if taken:
                    cut = (taken * t.credit.reduce_by_fraction).quantize(Decimal(1), ROUND_HALF_UP)
                    amt = max(ZERO, amt - cut)
                    note = f"reduced by {cut} for {taken} days"
            events.append(Txn(d, "credit", amt, note))
        if not t.carry_forward:
            for y in range(start.year + 1, as_of.year + 1):
                events.append(Txn(dt.date(y, 1, 1), "lapse", ZERO))

    events.sort(key=lambda e: (e.date, ORDER[e.kind]))
    bal = ZERO
    rows = []
    for e in events:
        change = ZERO
        note = e.note
        if e.kind == "opening":
            change = e.days - bal
        elif e.kind == "lapse":
            change = -bal
        elif e.kind == "credit":
            change = e.days
            if t.max_balance is not None and bal + change > t.max_balance:
                change = max(ZERO, t.max_balance - bal)
                note = (note + "; " if note else "") + f"capped at {t.max_balance}"
        elif e.kind == "adjustment":
            change = e.days
        elif e.kind == "debit":
            change = -e.days
        if e.kind == "lapse" and bal == 0:
            continue
        bal += change
        rows.append(
            {
                "date": e.date.isoformat(),
                "kind": e.kind,
                "days": fmt(change),
                "balance": fmt(bal),
                "note": note,
                "ref": e.ref,
            }
        )
    return rows


def balance(rows: list[dict]) -> Decimal:
    return Decimal(rows[-1]["balance"]) if rows else ZERO


def fmt(d: Decimal) -> str:
    """Days without a trailing .0 (12, 11.5)."""
    return to_text(d)
