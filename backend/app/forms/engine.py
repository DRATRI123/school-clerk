"""Form computation: auto-fill from master records, formulas, visibility, validation.

``analyze_form`` checks a definition once (at save time in the builder);
``compute_form`` runs on every recalculation and returns values, field
errors, and a calculation trace that is stored for audit.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.formula import (
    CircularReferenceError,
    Evaluator,
    FormulaError,
    ReferenceResolver,
    references,
    topological_order,
    validate,
)
from app.formula.evaluator import _MISSING
from app.formula.values import parse_date_text, to_text

from .catalog import CATALOG, COMPATIBLE
from .schema import NUMERIC_TYPES, FieldDef, FieldType, FormDefinitionSchema

MASTER_NAMESPACES = ("employee", "school", "student", "workspace")


@dataclass
class FormAnalysis:
    errors: list[dict] = field(default_factory=list)
    order: list[str] = field(default_factory=list)  # computed field keys in evaluation order
    dependencies: dict[str, list[str]] = field(default_factory=dict)
    mappings: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _known_fields(form: FormDefinitionSchema, extra_master: set[str]) -> set[str]:
    known = {f.key for f in form.fields}
    for f in form.fields:
        for c in f.columns or []:
            known.add(f"{f.key}.{c.key}")
    known |= set(CATALOG) | extra_master
    known |= {f"{ns}.custom.*" for ns in MASTER_NAMESPACES}
    return known


def analyze_form(form: FormDefinitionSchema, custom_master_fields: Mapping[str, str] | None = None) -> FormAnalysis:
    """Validate formulas, dependencies and mappings of a form definition."""
    a = FormAnalysis()
    custom = dict(custom_master_fields or {})
    known = _known_fields(form, set(custom))
    deps: dict[str, set[str]] = {}

    def check(owner: str, expr: str, extra_known: set[str] = frozenset()):
        tree, errs = validate(expr, known | extra_known)
        for e in errs:
            a.errors.append({"field": owner, **e})
        return references(tree) if tree is not None else set()

    for f in form.fields:
        if f.formula:
            deps[f.key] = check(f.key, f.formula)
        if f.visible_if:
            check(f.key, f.visible_if)
        for c in f.columns or []:
            row_known = {col.key for col in f.columns}
            if c.formula:
                refs = check(f"{f.key}.{c.key}", c.formula, row_known)
                row_deps = refs & row_known
                if c.key in row_deps:
                    a.errors.append(
                        {
                            "field": f"{f.key}.{c.key}",
                            "code": "circular_reference",
                            "message": "Column formula refers to itself",
                            "position": None,
                        }
                    )

    # table-level column formulas also need an order, checked per table
    for f in form.fields:
        if f.columns:
            col_deps = {c.key: references_safe(c.formula) & {x.key for x in f.columns} for c in f.columns if c.formula}
            try:
                topological_order(col_deps)
            except CircularReferenceError as exc:
                a.errors.append({"field": f.key, **exc.to_dict()})

    try:
        a.order = topological_order(deps)
    except CircularReferenceError as exc:
        a.errors.append({"field": exc.cycle[0], **exc.to_dict()})
    a.dependencies = {k: sorted(v) for k, v in deps.items()}

    # mapping checks: missing source, type mismatch, duplicate destinations
    for f in form.fields:
        if not f.source:
            continue
        src_type = None
        if f.source in CATALOG:
            src_type = CATALOG[f.source].type
        elif f.source in custom:
            src_type = custom[f.source]
        status = "ok"
        if src_type is None:
            status = "missing_source"
        elif f.type.value not in COMPATIBLE.get(src_type, {src_type}) and f.type.value != src_type:
            status = "type_mismatch"
        if f.formula:
            status = "conflict_formula_and_source"
        a.mappings.append(
            {
                "source": f.source,
                "destination": f.key,
                "source_type": src_type,
                "destination_type": f.type.value,
                "mode": f.source_mode,
                "status": status,
            }
        )
        if status != "ok":
            a.errors.append(
                {
                    "field": f.key,
                    "code": status,
                    "position": None,
                    "message": f"Mapping {f.source} → {f.key}: {status.replace('_', ' ')}",
                }
            )
    return a


def references_safe(expr: str | None) -> set[str]:
    if not expr:
        return set()
    tree, _ = validate(expr)
    return references(tree) if tree is not None else set()


# --------------------------------------------------------------------------
def coerce(f: FieldDef, value):
    """Convert raw input (JSON strings/numbers) to the runtime type of a field."""
    if value is None or value == "":
        return None
    t = f.type
    if t in NUMERIC_TYPES:
        if isinstance(value, bool):
            raise ValueError("expected a number")
        try:
            d = Decimal(str(value).replace(",", "").strip())
        except InvalidOperation as exc:
            raise ValueError("expected a number") from exc
        if t == FieldType.NUMBER and f.precision is None and d != d.to_integral_value():
            raise ValueError("expected a whole number")
        return d
    if t == FieldType.DATE:
        if isinstance(value, dt.datetime):
            return value.date()
        if isinstance(value, dt.date):
            return value
        d = parse_date_text(str(value))
        if d is None:
            raise ValueError("expected a date (DD/MM/YYYY)")
        return d
    if t in (FieldType.YES_NO, FieldType.CHECKBOX) and not f.options:
        if isinstance(value, bool):
            return value
        s = str(value).strip().lower()
        if s in ("true", "yes", "1", "હા"):
            return True
        if s in ("false", "no", "0", "ના"):
            return False
        raise ValueError("expected yes/no")
    if t == FieldType.MULTI_SELECT:
        return list(value) if isinstance(value, (list, tuple)) else [value]
    return value


def _round(f: FieldDef, value):
    if isinstance(value, Decimal) and f.precision is not None:
        return value.quantize(Decimal(1).scaleb(-f.precision), rounding=ROUND_HALF_UP)
    if isinstance(value, Decimal) and f.type == FieldType.CURRENCY:
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return value


@dataclass
class FormResult:
    values: dict
    errors: dict[str, list[dict]]
    visible: dict[str, bool]
    trace: list[dict]

    @property
    def ok(self) -> bool:
        return not self.errors


def compute_form(
    form: FormDefinitionSchema,
    values: Mapping[str, object],
    master: Mapping[str, Mapping[str, object]] | None = None,
    *,
    today: dt.date | None = None,
    resolver: ReferenceResolver | None = None,
    analysis: FormAnalysis | None = None,
) -> FormResult:
    """Compute a form submission.

    ``master`` is the live master data keyed by namespace, e.g.
    ``{"employee": {...}, "school": {...}}``. Mapped fields in ``live`` mode
    always reflect the master; ``prefill`` fields use the master value only
    when the user has not entered one.
    """
    analysis = analysis or analyze_form(form)
    if not analysis.ok:
        return FormResult(dict(values), {"__form__": analysis.errors}, {}, [])

    master = master or {}
    master_ctx = {ns: dict(v) for ns, v in master.items()}
    errors: dict[str, list[dict]] = {}
    trace: list[dict] = []
    out: dict[str, object] = {}

    def err(key, code, message):
        errors.setdefault(key, []).append({"code": code, "message": message})

    def master_value(path: str):
        cur: object = master_ctx
        for p in path.split("."):
            if not isinstance(cur, Mapping) or p not in cur:
                return None
            cur = cur[p]
        return cur

    # 1. inputs, auto-fill and coercion
    for f in form.fields:
        if f.is_computed:
            continue
        raw = values.get(f.key)
        if f.source and (f.source_mode == "live" or raw in (None, "")):
            raw = master_value(f.source)
        if raw in (None, "") and f.default is not None:
            raw = f.default
        if f.type == FieldType.REPEATING_TABLE:
            rows = []
            for i, row in enumerate(raw or []):
                new_row = {}
                for c in f.columns:
                    if c.is_computed:
                        continue
                    try:
                        new_row[c.key] = coerce(c, (row or {}).get(c.key))
                    except ValueError as exc:
                        err(f"{f.key}[{i}].{c.key}", "invalid", str(exc))
                        new_row[c.key] = None
                rows.append(new_row)
            out[f.key] = rows
            continue
        try:
            out[f.key] = coerce(f, raw)
        except ValueError as exc:
            err(f.key, "invalid", str(exc))
            out[f.key] = None

    def context():
        ctx = dict(master_ctx)
        ctx.update(out)
        return ctx

    fmap = form.field_map()

    # 2. row-level column formulas
    for f in form.fields:
        if f.type != FieldType.REPEATING_TABLE:
            continue
        col_deps = {c.key: references_safe(c.formula) & {x.key for x in f.columns} for c in f.columns if c.formula}
        cols = {c.key: c for c in f.columns}
        for i, row in enumerate(out[f.key]):
            for ck in topological_order(col_deps):
                c = cols[ck]
                row_ctx = context()
                row_ctx.update(row)
                try:
                    row[ck] = _round(c, Evaluator(row_ctx, today=today, resolver=resolver).evaluate(_parse(c.formula)))
                except FormulaError as exc:
                    err(f"{f.key}[{i}].{ck}", exc.code, exc.message)
                    row[ck] = None

    # 3. form-level formulas in dependency order
    for key in analysis.order:
        f = fmap[key]
        ctx = context()
        try:
            result = Evaluator(ctx, today=today, resolver=resolver).evaluate(_parse(f.formula))
            result = _round(f, result)
            out[key] = result
            trace.append(
                {
                    "field": key,
                    "formula": f.formula,
                    "inputs": {r: _jsonable(_get(ctx, r)) for r in sorted(references_safe(f.formula))},
                    "result": _jsonable(result),
                }
            )
        except FormulaError as exc:
            out[key] = None
            err(key, exc.code, exc.message)
            trace.append({"field": key, "formula": f.formula, "error": exc.to_dict()})

    # 4. visibility
    visible: dict[str, bool] = {}
    ctx = context()
    for f in form.fields:
        vis = not f.hidden
        if f.visible_if:
            try:
                vis = bool(Evaluator(ctx, today=today, resolver=resolver).evaluate(_parse(f.visible_if)))
            except FormulaError as exc:
                err(f.key, exc.code, f"Visibility rule: {exc.message}")
        visible[f.key] = vis

    # 5. validation of visible fields
    for f in form.fields:
        if not visible[f.key] and f.visible_if:
            continue
        v = out.get(f.key)
        if f.required and (v is None or v == "" or v == []):
            err(f.key, "required", "This field is required / આ માહિતી ફરજિયાત છે")
            continue
        if v is None:
            continue
        if f.options and f.type in (FieldType.DROPDOWN, FieldType.RADIO, FieldType.DEPENDENT_DROPDOWN):
            allowed = {o.value for o in f.options}
            if f.type == FieldType.DEPENDENT_DROPDOWN and f.depends_on:
                parent = out.get(f.depends_on)
                allowed = {o.value for o in f.options if o.parent in (None, parent)}
            if v not in allowed:
                err(f.key, "option", "Not an allowed choice")

        if f.validation is None:
            continue
        rule = f.validation
        msg = rule.message_en
        if isinstance(v, Decimal):
            if rule.min is not None and v < Decimal(str(rule.min)):
                err(f.key, "min", msg or f"Must be at least {rule.min}")
            if rule.max is not None and v > Decimal(str(rule.max)):
                err(f.key, "max", msg or f"Must be at most {rule.max}")
        if isinstance(v, str):
            if rule.min_length is not None and len(v) < rule.min_length:
                err(f.key, "min_length", msg or f"At least {rule.min_length} characters")
            if rule.max_length is not None and len(v) > rule.max_length:
                err(f.key, "max_length", msg or f"At most {rule.max_length} characters")
            if rule.pattern and not re.fullmatch(rule.pattern, v):
                err(f.key, "pattern", msg or "Invalid format")

    return FormResult(out, errors, visible, trace)


_PARSE_CACHE: dict[str, object] = {}


def _parse(expr: str):
    from app.formula import parse

    tree = _PARSE_CACHE.get(expr)
    if tree is None:
        tree = parse(expr)
        if len(_PARSE_CACHE) < 5000:
            _PARSE_CACHE[expr] = tree
    return tree


def _get(ctx, path):
    v = Evaluator(ctx)._resolve_path(path)
    return None if v is _MISSING else v


def _jsonable(v):
    if isinstance(v, Decimal):
        return to_text(v)
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    return v


to_jsonable = _jsonable
