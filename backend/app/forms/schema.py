"""Form definition schema produced by the drag-and-drop form builder.

A form is a flat list of fields (each with a unique ``key``) plus a layout
tree (tabs → sections → field keys with widths). Keeping fields flat makes
formulas, mappings and permissions independent of where a field is placed.
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")


class FieldType(str, Enum):
    # basic
    TEXT = "text"
    LONG_TEXT = "long_text"
    NUMBER = "number"
    DECIMAL = "decimal"
    CURRENCY = "currency"
    PERCENTAGE = "percentage"
    DATE = "date"
    TIME = "time"
    DATE_RANGE = "date_range"
    EMAIL = "email"
    MOBILE = "mobile"
    # selection
    DROPDOWN = "dropdown"
    MULTI_SELECT = "multi_select"
    RADIO = "radio"
    CHECKBOX = "checkbox"
    YES_NO = "yes_no"
    DEPENDENT_DROPDOWN = "dependent_dropdown"
    DYNAMIC_LOOKUP = "dynamic_lookup"
    # advanced
    FORMULA = "formula"
    EMPLOYEE_LOOKUP = "employee_lookup"
    STUDENT_LOOKUP = "student_lookup"
    SCHOOL_LOOKUP = "school_lookup"
    REFERENCE = "reference"
    REPEATING_TABLE = "repeating_table"
    FILE = "file"
    PHOTO = "photo"
    SIGNATURE = "signature"
    QR_CODE = "qr_code"
    BARCODE = "barcode"
    APPROVAL = "approval"


NUMERIC_TYPES = {FieldType.NUMBER, FieldType.DECIMAL, FieldType.CURRENCY, FieldType.PERCENTAGE}


class Option(BaseModel):
    value: str
    label_en: str
    label_gu: str | None = None
    parent: str | None = None  # for dependent dropdowns


class Validation(BaseModel):
    min: float | None = None
    max: float | None = None
    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None
    message_en: str | None = None
    message_gu: str | None = None

    @field_validator("pattern")
    @classmethod
    def _pattern_ok(cls, v):
        if v is not None:
            if len(v) > 200:
                raise ValueError("pattern too long")
            re.compile(v)
        return v


class FieldDef(BaseModel):
    key: str
    type: FieldType
    label_en: str
    label_gu: str | None = None
    help_en: str | None = None
    help_gu: str | None = None
    default: Any = None
    required: bool = False
    readonly: bool = False
    hidden: bool = False
    visible_if: str | None = None  # formula returning yes/no
    editable_roles: list[str] | None = None  # None = anyone who may edit the form
    width: int = Field(12, ge=1, le=12)
    precision: int | None = Field(None, ge=0, le=6)
    validation: Validation | None = None
    formula: str | None = None
    # Data mapping: master field key (employee.date_of_birth) that auto-fills this field
    source: str | None = None
    source_mode: str = Field("prefill", pattern="^(prefill|live)$")  # live = always from master, read-only
    options: list[Option] | None = None
    depends_on: str | None = None  # dependent dropdown parent field key
    lookup_entity: str | None = None
    columns: list[FieldDef] | None = None  # repeating table columns
    searchable: bool = False
    format: str | None = None  # display format, e.g. "DD/MM/YYYY" or "#,##,##0.00"

    @field_validator("key")
    @classmethod
    def _key_ok(cls, v):
        if not KEY_RE.match(v):
            raise ValueError("key must be lower_snake_case, start with a letter, max 63 chars")
        return v

    @model_validator(mode="after")
    def _type_rules(self):
        if self.type == FieldType.FORMULA and not self.formula:
            raise ValueError(f"formula field '{self.key}' needs a formula")
        if self.type == FieldType.REPEATING_TABLE and not self.columns:
            raise ValueError(f"table '{self.key}' needs columns")
        if self.type != FieldType.REPEATING_TABLE and self.columns:
            raise ValueError(f"only repeating tables have columns ('{self.key}')")
        if self.columns and any(c.type == FieldType.REPEATING_TABLE for c in self.columns):
            raise ValueError("nested repeating tables are not supported")
        return self

    @property
    def is_computed(self) -> bool:
        return bool(self.formula)


class LayoutSection(BaseModel):
    key: str
    title_en: str
    title_gu: str | None = None
    tab: str | None = None
    fields: list[str] = Field(default_factory=list)
    collapsed: bool = False


class FormDefinitionSchema(BaseModel):
    key: str
    title_en: str
    title_gu: str | None = None
    description: str | None = None
    entity: str | None = Field(None, description="master entity this form attaches to, e.g. 'employee'")
    fields: list[FieldDef]
    layout: list[LayoutSection] = Field(default_factory=list)

    @field_validator("key")
    @classmethod
    def _key_ok(cls, v):
        if not KEY_RE.match(v):
            raise ValueError("form key must be lower_snake_case")
        return v

    @model_validator(mode="after")
    def _unique_keys(self):
        seen = set()
        for f in self.fields:
            if f.key in seen:
                raise ValueError(f"duplicate field key '{f.key}'")
            seen.add(f.key)
            if f.columns:
                col_keys = [c.key for c in f.columns]
                if len(col_keys) != len(set(col_keys)):
                    raise ValueError(f"duplicate column key in table '{f.key}'")
        for s in self.layout:
            for k in s.fields:
                if k not in seen:
                    raise ValueError(f"layout section '{s.key}' references unknown field '{k}'")
        return self

    def field_map(self) -> dict[str, FieldDef]:
        return {f.key: f for f in self.fields}
