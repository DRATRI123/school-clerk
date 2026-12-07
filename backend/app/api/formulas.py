"""Formula engine and form computation endpoints."""

from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import or_, select

from app.forms.catalog import catalog_list
from app.forms.engine import analyze_form, compute_form, to_jsonable
from app.forms.schema import FormDefinitionSchema
from app.formula import Evaluator, FormulaError, describe_functions, parse, references, validate
from app.models import CustomFieldDefinition, FormulaDefinition
from app.sync.registry import ENTITIES

from .deps import WorkspaceContext, workspace_context

router = APIRouter(tags=["formulas & forms"])


@router.get("/formulas/functions")
def functions():
    """Function reference for the formula editor (Gujarati + English)."""
    return describe_functions()


class ValidateIn(BaseModel):
    expression: str = Field(max_length=5000)
    known_fields: list[str] | None = None


@router.post("/formulas/validate")
def validate_formula(body: ValidateIn):
    tree, errors = validate(body.expression, body.known_fields)
    return {"valid": not errors, "errors": errors, "references": sorted(references(tree)) if tree else []}


class EvaluateIn(BaseModel):
    expression: str = Field(max_length=5000)
    values: dict = Field(default_factory=dict)  # test values
    as_of: dt.date | None = None
    blank_as_zero: bool = False


@router.post("/formulas/evaluate")
def evaluate_formula(body: EvaluateIn):
    """Formula preview with test values. Results are previews, not approved figures."""
    try:
        result = Evaluator(body.values, today=body.as_of, blank_as_zero=body.blank_as_zero).evaluate(
            parse(body.expression)
        )
    except FormulaError as exc:
        return {"ok": False, "error": exc.to_dict()}
    return {"ok": True, "result": to_jsonable(result), "type": type(result).__name__}


@router.get("/formulas/effective/{key}")
def effective_formula(key: str, on: dt.date | None = None, ctx: WorkspaceContext = Depends(workspace_context)):
    """The version of a named formula in force on a date (e.g. the DA rate on 01/07/2025)."""
    ctx.require("form.read")
    on = on or dt.date.today()
    row = ctx.db.scalars(
        select(FormulaDefinition)
        .where(
            FormulaDefinition.key == key,
            FormulaDefinition.deleted_at.is_(None),
            FormulaDefinition.status == "active",
            FormulaDefinition.effective_from <= on,
            or_(FormulaDefinition.effective_to.is_(None), FormulaDefinition.effective_to >= on),
        )
        .order_by(FormulaDefinition.effective_from.desc())
    ).first()
    if row is None:
        raise HTTPException(404, f"No formula '{key}' in force on {on.isoformat()}")
    return ctx.records.to_dict("formula_definition", row)


@router.get("/mapping/catalog")
def mapping_catalog(ctx: WorkspaceContext = Depends(workspace_context)):
    """All master fields available for mapping, including tenant custom fields."""
    custom = ctx.db.scalars(select(CustomFieldDefinition).where(CustomFieldDefinition.deleted_at.is_(None))).all()
    return catalog_list() + [
        {
            "key": f"{c.entity}.custom.{c.key}",
            "type": c.definition.get("type", "text"),
            "label_en": c.definition.get("label_en", c.key),
            "label_gu": c.definition.get("label_gu"),
            "sensitive": False,
        }
        for c in custom
    ]


def _custom_types(ctx: WorkspaceContext) -> dict[str, str]:
    rows = ctx.db.scalars(select(CustomFieldDefinition).where(CustomFieldDefinition.deleted_at.is_(None))).all()
    return {f"{c.entity}.custom.{c.key}": c.definition.get("type", "text") for c in rows}


def _form(definition: dict) -> FormDefinitionSchema:
    try:
        return FormDefinitionSchema.model_validate(definition)
    except ValidationError as exc:
        raise HTTPException(422, detail={"code": "invalid_definition", "errors": exc.errors(include_url=False)})


@router.post("/forms/analyze")
def analyze(definition: dict, ctx: WorkspaceContext = Depends(workspace_context)):
    """Builder save-time check: formula errors, cycles, dependency graph, mapping status."""
    a = analyze_form(_form(definition), _custom_types(ctx))
    return {
        "ok": a.ok,
        "errors": a.errors,
        "evaluation_order": a.order,
        "dependencies": a.dependencies,
        "mappings": a.mappings,
    }


class ComputeIn(BaseModel):
    values: dict = Field(default_factory=dict)
    employee_id: uuid.UUID | None = None
    school_id: uuid.UUID | None = None
    as_of: dt.date | None = None
    save: bool = False
    submission_id: uuid.UUID | None = None


def master_context(ctx: WorkspaceContext, employee_id=None, school_id=None) -> dict:
    """Live master data for a form, honouring the reader's permissions."""
    svc = ctx.records
    out: dict = {}
    if employee_id:
        emp = svc.to_dict("employee", svc.get("employee", employee_id))
        emp.update({"custom": emp.get("custom") or {}})
        out["employee"] = emp
        school_id = school_id or emp.get("school_id")
    if school_id:
        out["school"] = svc.to_dict("school", svc.get("school", school_id))
    return out


def make_resolver(ctx: WorkspaceContext, master: dict):
    """LOOKUP/REFERENCE: only entities the user can read, through RecordService."""
    svc = ctx.records

    def resolve(entity: str, record_id: str | None, field: str):
        if entity not in ENTITIES:
            raise KeyError(entity)
        if record_id is None:
            data = master.get(entity)
            if data is None:
                raise KeyError(entity)
        else:
            try:
                data = svc.to_dict(entity, svc.get(entity, record_id))
            except Exception as exc:
                raise PermissionError(str(exc)) from exc
        spec = ENTITIES[entity]
        if field in spec.sensitive and not ctx.actor.can("employee.sensitive.read"):
            raise PermissionError(field)
        if field.startswith("custom."):
            return (data.get("custom") or {}).get(field[7:])
        if field not in data:
            raise KeyError(field)
        return data[field]

    return resolve


@router.post("/forms/{form_id}/compute")
def compute(form_id: uuid.UUID, body: ComputeIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Recalculate a form against live master data; optionally save the submission."""
    svc = ctx.records
    fd = svc.get("form_definition", form_id)
    form = _form(fd.definition)
    master = master_context(ctx, body.employee_id, body.school_id)
    res = compute_form(
        form,
        body.values,
        master,
        today=body.as_of,
        resolver=make_resolver(ctx, master),
        analysis=analyze_form(form, _custom_types(ctx)),
    )
    out = {
        "ok": res.ok,
        "values": to_jsonable(res.values),
        "errors": res.errors,
        "visible": res.visible,
        "trace": res.trace,
        "notice": "Calculated values are for preparation only and must be verified against the applicable "
        "rules before official use. / ગણતરી તૈયારી માટે છે; સત્તાવાર ઉપયોગ પહેલાં નિયમો મુજબ ચકાસણી કરો.",
    }
    if body.save:
        ctx.require("form.fill")
        fields = {
            "form_id": str(fd.id),
            "form_version": fd.form_version,
            "employee_id": str(body.employee_id) if body.employee_id else None,
            "school_id": str(body.school_id) if body.school_id else None,
            "values": to_jsonable(body.values),
            "computed": out["values"],
            "calculation_trace": res.trace,
            "status": "draft",
        }
        if body.submission_id:
            sub = svc.update("form_submission", body.submission_id, fields)
        else:
            sub = svc.create("form_submission", fields)
        ctx.commit()
        out["submission_id"] = str(sub.id)
        out["submission_version"] = sub.version
    return out


class PreviewIn(BaseModel):
    definition: dict
    values: dict = Field(default_factory=dict)
    employee_id: uuid.UUID | None = None
    school_id: uuid.UUID | None = None
    as_of: dt.date | None = None


@router.post("/forms/preview")
def preview(body: PreviewIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Live preview for the form builder: compute an unsaved definition. Nothing is stored."""
    ctx.require("form.read")
    form = _form(body.definition)
    analysis = analyze_form(form, _custom_types(ctx))
    master = master_context(ctx, body.employee_id, body.school_id)
    res = compute_form(
        form, body.values, master, today=body.as_of, resolver=make_resolver(ctx, master), analysis=analysis
    )
    return {
        "ok": res.ok,
        "values": to_jsonable(res.values),
        "errors": res.errors,
        "visible": res.visible,
        "trace": res.trace,
        "analysis": {
            "errors": analysis.errors,
            "evaluation_order": analysis.order,
            "dependencies": analysis.dependencies,
            "mappings": analysis.mappings,
        },
    }
