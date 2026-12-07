"""Retention: which documents have been kept longer than their category's approved
policy requires. The report only lists them; nothing is ever deleted automatically."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

NOTICE_EN = (
    "Retention periods come from the policies approved in this workspace. Check them against the "
    "applicable government record-retention rules and get the competent authority's sanction before "
    "destroying any record. Nothing is deleted automatically."
)
NOTICE_GU = (
    "જાળવણી સમયગાળા આ કાર્યક્ષેત્રમાં મંજૂર થયેલી નીતિઓ પરથી છે. કોઈપણ રેકર્ડ નાશ કરતાં પહેલાં લાગુ "
    "સરકારી રેકર્ડ-જાળવણી નિયમો સાથે ચકાસો અને સક્ષમ અધિકારીની મંજૂરી મેળવો. કશું આપમેળે કાઢી નાખવામાં આવતું નથી."
)


def add_years(d: dt.date, years: int) -> dt.date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 February → 28 February
        return d.replace(year=d.year + years, day=28)


@dataclass(frozen=True)
class Rule:
    category: str
    keep_years: int | None  # None = forever
    policy_id: str


def retain_until(basis: dt.date, rule: Rule) -> dt.date | None:
    return None if rule.keep_years is None else add_years(basis, rule.keep_years)


def past_retention(docs: list[dict], rules: dict[str, Rule], as_of: dt.date) -> dict:
    """``docs``: dicts with id, title, category, document_date (date|None), created_at (date).
    The basis date is the document's own date when known, otherwise its upload date."""
    rows, no_policy = [], {}
    kept_forever = 0
    for d in docs:
        rule = rules.get(d["category"])
        if rule is None:
            no_policy[d["category"]] = no_policy.get(d["category"], 0) + 1
            continue
        basis = d.get("document_date") or d["created_at"]
        until = retain_until(basis, rule)
        if until is None:
            kept_forever += 1
            continue
        if until <= as_of:
            rows.append(
                {
                    "id": d["id"],
                    "title": d["title"],
                    "category": d["category"],
                    "linked_entity": d.get("linked_entity"),
                    "linked_id": d.get("linked_id"),
                    "basis_date": basis.isoformat(),
                    "keep_years": rule.keep_years,
                    "retain_until": until.isoformat(),
                    "days_past": (as_of - until).days,
                    "policy_id": rule.policy_id,
                }
            )
    rows.sort(key=lambda r: (r["retain_until"], r["title"]))
    return {
        "as_of": as_of.isoformat(),
        "past_retention": rows,
        "kept_forever": kept_forever,
        "categories_without_policy": [{"category": k, "documents": v} for k, v in sorted(no_policy.items())],
        "notice_en": NOTICE_EN,
        "notice_gu": NOTICE_GU,
    }
