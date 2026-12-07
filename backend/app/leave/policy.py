"""Leave policy schema: every leave type and its credit/debit rule is data."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, Field, model_validator

from app.forms.schema import KEY_RE


class Credit(BaseModel):
    # half_yearly / yearly credit in advance on fixed dates ("MM-DD"); none = no balance kept
    mode: str = Field("none", pattern="^(none|periodic)$")
    days: Decimal = Decimal(0)  # per credit date
    on: list[str] = Field(default_factory=list)  # e.g. ["01-01", "07-01"]
    prorate_on_joining: bool = True  # first credit: days × completed months left ÷ months in period
    # credit reduced by this fraction of the days of the types below taken in the
    # previous period (e.g. 1/10 of EOL), never below zero
    reduce_by_fraction: Decimal | None = None
    reduce_by_types: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _dates(self):
        for d in self.on:
            mm, _, dd = d.partition("-")
            if not (mm.isdigit() and dd.isdigit() and 1 <= int(mm) <= 12 and 1 <= int(dd) <= 28):
                raise ValueError(f"credit date '{d}' must be MM-DD with day 1–28")
        if self.mode == "periodic" and not self.on:
            raise ValueError("periodic credit needs at least one date")
        return self


class LeaveType(BaseModel):
    key: str
    label_en: str
    label_gu: str | None = None
    credit: Credit = Field(default_factory=Credit)
    max_balance: Decimal | None = None
    carry_forward: bool = True  # False → unused balance lapses on 1 January
    debit_from: str | None = None  # debit another type's balance (commuted → hpl)
    debit_factor: Decimal = Decimal(1)  # commuted leave: 2 days of HPL per day
    count: str = Field("calendar", pattern="^(calendar|exclude_sundays)$")
    max_days_per_application: Decimal | None = None
    half_days: bool = False
    posts_to_service_book: bool = True
    qualifying_for_pension: bool = True
    encashable: bool = False  # balance offered to the pension worksheet for leave encashment
    reference: str | None = Field(None, max_length=300)
    note: str | None = Field(None, max_length=1000)

    @model_validator(mode="after")
    def _key(self):
        if not KEY_RE.match(self.key):
            raise ValueError(f"leave type key '{self.key}' must be lower_snake_case")
        return self

    @property
    def keeps_balance(self) -> bool:
        return self.credit.mode != "none"


class PolicyDefinition(BaseModel):
    description_en: str | None = None
    description_gu: str | None = None
    disclaimer_en: str | None = None
    disclaimer_gu: str | None = None
    references: list[dict] = Field(default_factory=list)
    types: list[LeaveType] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self):
        keys = [t.key for t in self.types]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate leave type keys")
        by = {t.key: t for t in self.types}
        for t in self.types:
            if t.debit_from:
                src = by.get(t.debit_from)
                if src is None or not src.keeps_balance or src.debit_from:
                    raise ValueError(f"'{t.key}' debits '{t.debit_from}', which must be a type with its own balance")
            for r in t.credit.reduce_by_types:
                if r not in by:
                    raise ValueError(f"'{t.key}' reduces credit by unknown type '{r}'")
        return self

    def type(self, key: str) -> LeaveType:
        for t in self.types:
            if t.key == key:
                return t
        raise KeyError(key)
