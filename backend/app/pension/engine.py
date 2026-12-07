"""Compute a pension worksheet from a rule pack."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from app.forms.engine import analyze_form, compute_form, to_jsonable

from .rules import CHECK_PREFIX, SERVICE_FIELDS, PackDefinition, to_form

NOTICE_EN = (
    "Prepared with the rule pack shown. These figures are an aid for preparing the pension "
    "proposal; they are not a sanction. The sanctioning authority's calculation is final."
)
NOTICE_GU = (
    "દર્શાવેલ નિયમ-સંગ્રહ મુજબ તૈયાર કરેલ. આ આંકડા પેન્શન દરખાસ્ત તૈયાર કરવા માટેની સહાય છે, "
    "મંજૂરી નથી. મંજૂરી આપનાર સત્તાધિકારીની ગણતરી અંતિમ ગણાશે."
)


@dataclass
class CaseResult:
    values: dict
    errors: dict
    trace: list
    checklist: list[dict]
    missing_documents: list[str]
    analysis_errors: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and not self.analysis_errors


def analyze_pack(pack: PackDefinition, custom_master: dict | None = None) -> list[dict]:
    """Formula, reference and cycle errors of a pack (empty list = computable)."""
    form = to_form(pack)
    return analyze_form(form, {**SERVICE_FIELDS, **(custom_master or {})}).errors


def compute_case(
    pack: PackDefinition,
    inputs: dict,
    overrides: dict,
    master: dict,
    checklist_state: dict,
    *,
    today: dt.date | None = None,
    resolver=None,
    custom_master: dict | None = None,
) -> CaseResult:
    form = to_form(pack, overrides)
    analysis = analyze_form(form, {**SERVICE_FIELDS, **(custom_master or {})})
    if not analysis.ok:
        return CaseResult({}, {}, [], [], [], analysis.errors)

    input_keys = {i.key for i in pack.inputs}
    values = {k: v for k, v in (inputs or {}).items() if k in input_keys}
    for key, o in (overrides or {}).items():
        values[key] = o.get("value")
    res = compute_form(form, values, master, today=today, resolver=resolver, analysis=analysis)

    for t in res.trace:  # mark overridden steps in the trace
        if t.get("field") in overrides:
            t["override"] = True
    trace = [*res.trace]
    for key, o in (overrides or {}).items():
        trace.append({"field": key, "override": True, "result": o.get("value"), "reason": o.get("reason")})

    checklist, missing = [], []
    for c in pack.checklist:
        required = bool(res.values.get(f"{CHECK_PREFIX}{c.key}"[:63]))
        state = (checklist_state or {}).get(c.key) or {}
        received = bool(state.get("received"))
        checklist.append(
            {
                "key": c.key,
                "label_en": c.label_en,
                "label_gu": c.label_gu,
                "reference": c.reference,
                "required": required,
                "received": received,
                "note": state.get("note"),
            }
        )
        if required and not received:
            missing.append(c.key)

    values = {k: v for k, v in res.values.items() if not k.startswith(CHECK_PREFIX)}
    errors = {k: v for k, v in res.errors.items() if not k.startswith(CHECK_PREFIX)}
    return CaseResult(to_jsonable(values), errors, trace, checklist, missing)
