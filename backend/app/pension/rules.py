"""Rule-pack definition schema and its translation to a computable form.

A rule pack is pure configuration::

    parameters  fixed values from the rules/GRs (superannuation age, rates, ceilings)
    inputs      per-case values (last pay, leave balance), optionally auto-filled
                from the employee master or the service-book summary
    rules       named formulas (qualifying service, pension, gratuity, ...)
    checklist   documents for the proposal, each with a "required if" formula

It is compiled to a :class:`FormDefinitionSchema` so the existing form engine does
dependency ordering, cycle detection, Decimal rounding and the calculation trace.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator

from app.forms.schema import KEY_RE, FieldDef, FieldType, FormDefinitionSchema

VALUE_TYPES = {"number", "decimal", "currency", "percentage", "date", "text", "yes_no"}

# Values the engine provides besides the employee/school master (see service_summary.py)
SERVICE_FIELDS = {
    "service.first_appointment_date": "date",
    "service.non_qualifying_days": "number",
    "service.non_qualifying_periods": "number",
    "service.pending_entries": "number",
    "service.last_event_date": "date",
    "case.retirement_type": "text",
    "leave.encashable_balance": "number",
}


class Reference(BaseModel):
    code: str = Field(max_length=200)  # GR / rule number
    title: str | None = Field(None, max_length=500)
    date: str | None = None


class _Item(BaseModel):
    key: str
    label_en: str
    label_gu: str | None = None
    reference: str | None = Field(None, max_length=300)
    note: str | None = Field(None, max_length=1000)

    @model_validator(mode="after")
    def _key_ok(self):
        if not KEY_RE.match(self.key):
            raise ValueError(f"key '{self.key}' must be lower_snake_case")
        return self


class Parameter(_Item):
    type: str = "decimal"
    value: Any = None

    @model_validator(mode="after")
    def _type_ok(self):
        if self.type not in VALUE_TYPES:
            raise ValueError(f"parameter '{self.key}': unknown type {self.type}")
        return self


class Input(_Item):
    type: str = "decimal"
    source: str | None = None
    source_mode: str = Field("prefill", pattern="^(prefill|live)$")
    required: bool = False
    default: Any = None

    @model_validator(mode="after")
    def _type_ok(self):
        if self.type not in VALUE_TYPES:
            raise ValueError(f"input '{self.key}': unknown type {self.type}")
        return self


class Rule(_Item):
    type: str = "decimal"
    formula: str
    precision: int | None = Field(None, ge=0, le=6)
    overridable: bool = True
    headline: bool = False  # shown in the summary at the top of the worksheet

    @model_validator(mode="after")
    def _type_ok(self):
        if self.type not in VALUE_TYPES:
            raise ValueError(f"rule '{self.key}': unknown type {self.type}")
        return self


class ChecklistItem(_Item):
    required_if: str = "TRUE"


class ServiceConfig(BaseModel):
    # Service-book entries that do not count as qualifying service, as
    # "event_type" or "event_type:details.leave_type", e.g. "leave:eol", "suspension".
    # An entry with details.qualifying == false is always excluded too.
    non_qualifying_events: list[str] = Field(default_factory=list)
    count_unapproved_entries: bool = False


class PackDefinition(BaseModel):
    description_en: str | None = None
    description_gu: str | None = None
    disclaimer_en: str | None = None
    disclaimer_gu: str | None = None
    references: list[Reference] = Field(default_factory=list)
    service: ServiceConfig = Field(default_factory=ServiceConfig)
    parameters: list[Parameter] = Field(default_factory=list)
    inputs: list[Input] = Field(default_factory=list)
    rules: list[Rule] = Field(min_length=1)
    checklist: list[ChecklistItem] = Field(default_factory=list)
    retirement_date_rule: str | None = None  # rule key used by the retirement calendar

    @model_validator(mode="after")
    def _unique(self):
        keys = [x.key for x in self.parameters + self.inputs + self.rules]
        dup = {k for k in keys if keys.count(k) > 1}
        if dup:
            raise ValueError(f"duplicate keys: {', '.join(sorted(dup))}")
        if self.retirement_date_rule and self.retirement_date_rule not in {r.key for r in self.rules}:
            raise ValueError(f"retirement_date_rule '{self.retirement_date_rule}' is not a rule")
        return self


CHECK_PREFIX = "chk_"


def to_form(pack: PackDefinition, overrides: dict | None = None, key: str = "pension_case") -> FormDefinitionSchema:
    """Compile a pack to a form. Overridden rules become plain inputs, so their
    dependants recalculate from the overridden value."""
    overrides = overrides or {}
    fields: list[FieldDef] = []
    for p in pack.parameters:
        fields.append(
            FieldDef(
                key=p.key,
                type=FieldType(p.type),
                label_en=p.label_en,
                label_gu=p.label_gu,
                default=p.value,
                readonly=True,
            )
        )
    for i in pack.inputs:
        fields.append(
            FieldDef(
                key=i.key,
                type=FieldType(i.type),
                label_en=i.label_en,
                label_gu=i.label_gu,
                source=i.source,
                source_mode=i.source_mode,
                required=i.required,
                default=i.default,
            )
        )
    for r in pack.rules:
        fields.append(
            FieldDef(
                key=r.key,
                type=FieldType(r.type),
                label_en=r.label_en,
                label_gu=r.label_gu,
                precision=r.precision,
                formula=None if r.key in overrides else r.formula,
            )
        )
    for c in pack.checklist:
        fields.append(
            FieldDef(
                key=f"{CHECK_PREFIX}{c.key}"[:63], type=FieldType.YES_NO, label_en=c.label_en, formula=c.required_if
            )
        )
    return FormDefinitionSchema(key=key, title_en="Pension case", fields=fields)
