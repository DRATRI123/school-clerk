"""Salary pack schema and its translation to a computable form.

A salary pack is pure configuration (approved before use, frozen once approved)::

    pay_matrix   levels × cells (7th CPC style), used to place pay and for increments
    increment    the annual increment date and eligibility
    pay_fixation the pay fixation rule on promotion (notional increments, placement)
    parameters   fixed values from the GRs (DA %, HRA % by city class, PT slab, ...)
    inputs       per-employee monthly values (LWP days, arrears, TDS entered by hand)
    rules        named intermediate formulas (paid days, pay for DA, ...)
    heads        allowance / deduction / employer-contribution heads, each a formula
                 with its own rounding policy and optional min/max (after rounding);
                 ``manual`` heads take an entered value

It is compiled to a :class:`FormDefinitionSchema` so the existing form engine does
dependency ordering, cycle detection, Decimal arithmetic and the calculation trace.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field, model_validator

from app.forms.schema import KEY_RE, FieldDef, FieldType, FormDefinitionSchema

VALUE_TYPES = {"number", "decimal", "currency", "percentage", "text", "yes_no"}
HEAD_KINDS = ("earning", "deduction", "employer")
TOTALS = ("gross", "total_deductions", "net", "employer_total")
MANUAL_PREFIX = "in_"

# Values the salary engine supplies to formulas besides the employee/school master.
ENGINE_FIELDS = {
    "pay.basic": "currency",  # employee.basic_pay as a number
    "pay.level": "number",  # numeric part of employee.pay_level
    "pay.cell": "number",  # 1-based cell of the basic pay in the pay matrix (blank if not a cell)
    "pay.scheme": "text",  # employee.pension_scheme, upper case ("NPS", "GPF", "CPF", ...)
    "run.year": "number",
    "run.month": "number",
    "run.days_in_month": "number",
    "run.city_class": "text",
    "leave.lwp_days": "number",  # approved leave without pay (pack lwp_leave_types) in the month
}


class Reference(BaseModel):
    code: str = Field(max_length=200)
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
        if not KEY_RE.match(self.key) or len(self.key) > 40:
            raise ValueError(f"key '{self.key}' must be lower_snake_case (max 40 characters)")
        if self.key in TOTALS:
            raise ValueError(f"key '{self.key}' is reserved for the bill totals")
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
    source: str | None = None  # e.g. leave.lwp_days (prefilled, the user may change it)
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

    @model_validator(mode="after")
    def _type_ok(self):
        if self.type not in VALUE_TYPES:
            raise ValueError(f"rule '{self.key}': unknown type {self.type}")
        return self


class Rounding(BaseModel):
    # nearest: half-up to the nearest multiple; up/down: to the next/previous multiple;
    # none: kept to the paisa
    mode: str = Field("nearest", pattern="^(nearest|up|down|none)$")
    to: Decimal = Field(Decimal(1), gt=0, le=1000)

    def wrap(self, expr: str) -> str:
        if self.mode == "none":
            return f"({expr})"
        to = format(self.to.normalize(), "f")
        if self.mode == "nearest":
            return f"ROUND(({expr}), 0)" if self.to == 1 else f"MROUND(({expr}), {to})"
        return f"{'CEILING' if self.mode == 'up' else 'FLOOR'}(({expr}), {to})"

    def label(self) -> str:
        return "none" if self.mode == "none" else f"{self.mode} {format(self.to.normalize(), 'f')}"


class Head(_Item):
    kind: str = Field(pattern="^(earning|deduction|employer)$")
    # formula for the amount; for a manual head it is the default when nothing is entered
    formula: str | None = None
    manual: bool = False
    rounding: Rounding = Field(default_factory=Rounding)
    overridable: bool = True
    short_gu: str | None = Field(None, max_length=40)  # register column heading
    short_en: str | None = Field(None, max_length=40)
    # Optional floor / ceiling (₹ per month), applied after rounding. The floor applies only
    # when the rounded amount is above zero (a head that does not apply stays nil).
    min_amount: Decimal | None = Field(None, ge=0)
    max_amount: Decimal | None = Field(None, ge=0)

    @model_validator(mode="after")
    def _formula_or_manual(self):
        if not self.formula and not self.manual:
            raise ValueError(f"head '{self.key}' needs a formula or must be manual")
        if self.min_amount is not None and self.max_amount is not None and self.min_amount > self.max_amount:
            raise ValueError(f"head '{self.key}': min_amount is above max_amount")
        return self

    def wrap(self, expr: str) -> str:
        """Rounding, then the ceiling, then the floor."""
        out = self.rounding.wrap(expr)
        if self.max_amount is not None:
            out = f"MIN({out}, {_num(self.max_amount)})"
        if self.min_amount is not None:
            out = f"IF(({out}) > 0, MAX({out}, {_num(self.min_amount)}), {out})"
        return out

    def caps_label(self) -> str | None:
        parts = []
        if self.min_amount is not None:
            parts.append(f"min {_num(self.min_amount)}")
        if self.max_amount is not None:
            parts.append(f"max {_num(self.max_amount)}")
        return ", ".join(parts) or None


def _num(d: Decimal) -> str:
    return format(d.normalize(), "f")


class MatrixLevel(BaseModel):
    key: str = Field(min_length=1, max_length=10)  # "1", "10", "13A"
    label: str | None = Field(None, max_length=100)
    cells: list[Decimal] = Field(min_length=1, max_length=60)

    @model_validator(mode="after")
    def _ascending(self):
        if any(b <= a for a, b in zip(self.cells, self.cells[1:], strict=False)):
            raise ValueError(f"pay level {self.key}: cells must increase")
        return self


class PayMatrix(BaseModel):
    reference: str | None = Field(None, max_length=300)
    levels: list[MatrixLevel] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique(self):
        keys = [normalize_level(x.key) for x in self.levels]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate pay levels")
        return self

    def level(self, key: str | None) -> MatrixLevel | None:
        k = normalize_level(key)
        return next((x for x in self.levels if normalize_level(x.key) == k), None) if k else None


class IncrementConfig(BaseModel):
    date: str = Field("07-01", pattern=r"^\d\d-\d\d$")  # MM-DD
    min_months_service: int = Field(6, ge=0, le=24)
    reference: str | None = Field(None, max_length=300)


class PayFixationConfig(BaseModel):
    """Pay fixation on promotion, as data. The helper moves the pay ``notional_increments``
    cells up in the current level, then places it in the promotion level: the first cell
    equal to or higher than that pay (``equal_or_next_higher``) or strictly higher
    (``next_higher``). Below the entry pay of the new level, the entry pay is used."""

    notional_increments: int = Field(1, ge=0, le=5)
    placement: str = Field("equal_or_next_higher", pattern="^(equal_or_next_higher|next_higher)$")
    # at the top of the current level: use the top cell as the notional pay, or refuse
    at_top_of_level: str = Field("use_top", pattern="^(use_top|refuse)$")
    reference: str | None = Field(None, max_length=300)
    note: str | None = Field(None, max_length=1000)


class SalaryPackDefinition(BaseModel):
    description_en: str | None = None
    description_gu: str | None = None
    disclaimer_en: str | None = None
    disclaimer_gu: str | None = None
    references: list[Reference] = Field(default_factory=list)
    pay_matrix: PayMatrix = Field(default_factory=PayMatrix)
    increment: IncrementConfig = Field(default_factory=IncrementConfig)
    pay_fixation: PayFixationConfig = Field(default_factory=PayFixationConfig)
    city_classes: list[str] = Field(default_factory=lambda: ["X", "Y", "Z"])
    default_city_class: str = "Z"
    lwp_leave_types: list[str] = Field(default_factory=lambda: ["eol"])
    parameters: list[Parameter] = Field(default_factory=list)
    inputs: list[Input] = Field(default_factory=list)
    rules: list[Rule] = Field(default_factory=list)
    heads: list[Head] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self):
        keys = [x.key for x in self.parameters + self.inputs + self.rules + self.heads]
        keys += [f"{MANUAL_PREFIX}{h.key}" for h in self.heads if h.manual]
        dup = {k for k in keys if keys.count(k) > 1}
        if dup:
            raise ValueError(f"duplicate keys: {', '.join(sorted(dup))}")
        if self.default_city_class not in self.city_classes:
            raise ValueError("default_city_class must be one of city_classes")
        if not any(h.kind == "earning" for h in self.heads):
            raise ValueError("a salary pack needs at least one earning head")
        return self

    def head(self, key: str) -> Head | None:
        return next((h for h in self.heads if h.key == key), None)

    def heads_of(self, kind: str) -> list[Head]:
        return [h for h in self.heads if h.kind == kind]


def normalize_level(key: str | None) -> str | None:
    if key is None:
        return None
    s = str(key).strip().upper()
    for p in ("LEVEL", "LVL", "L-", "L"):
        if s.startswith(p) and len(s) > len(p) and (s[len(p) :].strip(" -")[:1].isdigit()):
            s = s[len(p) :].strip(" -")
            break
    return s or None


def _sum(keys: list[str]) -> str:
    return " + ".join(keys) if keys else "0"


def to_form(pack: SalaryPackDefinition, overrides: dict | None = None) -> FormDefinitionSchema:
    """Compile a pack. Overridden heads become plain inputs (value entered with a reason),
    so the totals and any dependent heads use the overridden amount."""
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
                formula=r.formula,
            )
        )
    for h in pack.heads:
        if h.manual:
            fields.append(FieldDef(key=f"{MANUAL_PREFIX}{h.key}", type=FieldType.CURRENCY, label_en=h.label_en))
        if h.key in overrides:
            fields.append(FieldDef(key=h.key, type=FieldType.CURRENCY, label_en=h.label_en, label_gu=h.label_gu))
            continue
        expr = h.formula or "0"
        if h.manual:
            expr = f"COALESCE({MANUAL_PREFIX}{h.key}, {expr})"
        fields.append(
            FieldDef(
                key=h.key,
                type=FieldType.CURRENCY,
                label_en=h.label_en,
                label_gu=h.label_gu,
                formula=h.wrap(expr),
            )
        )
    keys = {k: [h.key for h in pack.heads_of(k)] for k in HEAD_KINDS}
    for key, expr, en in (
        ("gross", _sum(keys["earning"]), "Gross pay"),
        ("total_deductions", _sum(keys["deduction"]), "Total deductions"),
        ("net", "gross - total_deductions", "Net pay"),
        ("employer_total", _sum(keys["employer"]), "Employer contributions"),
    ):
        fields.append(FieldDef(key=key, type=FieldType.CURRENCY, label_en=en, formula=expr))
    return FormDefinitionSchema(key="salary_bill", title_en="Salary bill", fields=fields)
