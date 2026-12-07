"""Workflow definition schema: ordered steps are data, edited in the UI and approved before use."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

from app.forms.schema import KEY_RE
from app.formula import validate

ACTIONS = ("approve", "reject", "return", "comment")


class StepDef(BaseModel):
    key: str = Field(max_length=63)
    name_en: str = Field(min_length=1, max_length=300)
    name_gu: str | None = Field(None, max_length=300)
    role: str = Field(min_length=1, max_length=50)  # built-in or custom role key
    # the acting user must have access to the record's school (memberships limited to schools)
    same_school: bool = False
    actions: list[str] = Field(default_factory=lambda: list(ACTIONS))
    # safe formula over the record's fields; the step is skipped when it is false,
    # e.g. "days > 10" sends long leave on to the headmaster
    condition: str | None = Field(None, max_length=2000)
    sla_days: int | None = Field(None, ge=0, le=365)

    @model_validator(mode="after")
    def _check(self):
        if not KEY_RE.match(self.key):
            raise ValueError(f"step key '{self.key}' must be lower_snake_case")
        bad = [a for a in self.actions if a not in ACTIONS]
        if bad:
            raise ValueError(f"unknown action(s): {', '.join(bad)}")
        if "approve" not in self.actions:
            raise ValueError(f"step '{self.key}' must allow approve")
        if self.condition is not None and not self.condition.strip():
            self.condition = None
        return self


class WorkflowDef(BaseModel):
    description_en: str | None = Field(None, max_length=2000)
    description_gu: str | None = Field(None, max_length=2000)
    steps: list[StepDef] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def _unique(self):
        keys = [s.key for s in self.steps]
        if len(keys) != len(set(keys)):
            raise ValueError("step keys must be unique")
        return self


def check_conditions(defn: WorkflowDef, known_fields: set[str] | None) -> list[dict]:
    """Static check of every step condition (syntax, functions, and fields when known)."""
    errors = []
    for s in defn.steps:
        if s.condition:
            _, errs = validate(s.condition, known_fields)
            errors += [e | {"step": s.key} for e in errs]
    return errors
