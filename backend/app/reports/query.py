"""Declarative report queries.

A report is JSON validated by :class:`ReportQuery`; it names an entity from the
sync registry, whitelisted fields (``EntitySpec.fields``, optionally reached
through a known foreign key such as ``employee.name_gu`` or
``employee.school.name_en``), filters, grouping, aggregates and sorting.

Nothing a user sends becomes SQL text. The query is compiled onto
``RecordService.query(entity)``, so tenant/workspace isolation (the ORM hook),
the entity read permission and soft-delete filtering always apply; related
entities need their own read permission, are joined only when not deleted, and
school-scoped members only see rows of their schools. Sensitive fields can be
shown (masked without ``employee.sensitive.read``) but never filtered, grouped,
sorted or aggregated, because they are encrypted at rest.

Grouping and aggregates are computed in Python with :class:`~decimal.Decimal`
so totals are exact on SQLite and PostgreSQL alike.
"""

from __future__ import annotations

import calendar
import datetime as dt
import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import JSON, Boolean, Date, DateTime, Integer, Numeric, String, Uuid, and_, inspect, or_, select
from sqlalchemy.orm import aliased
from sqlalchemy.types import TypeDecorator

from app.core import crypto
from app.forms.catalog import CATALOG
from app.models import Employee, School
from app.sync.registry import ENTITIES, ENTITY_PERMISSIONS, EntitySpec, to_json
from app.sync.service import Forbidden, RecordService, ServiceError

MAX_SCAN = 20000  # rows read for one run; beyond this the user must narrow the filters
MAX_RELATION_DEPTH = 2
NOT_REPORTABLE = {"report_definition"}
SENSITIVE_PERMISSION = "employee.sensitive.read"
NO_VALUE_OPS = {"is_empty", "not_empty"}
PATH_PATTERN = r"^[a-z_][a-z0-9_]{0,62}(\.[a-z_][a-z0-9_]{0,62}){0,2}$"

ENTITY_LABELS: dict[str, tuple[str, str]] = {
    "school": ("School", "શાળા"),
    "employee": ("Employee", "કર્મચારી"),
    "service_event": ("Service book entry", "સેવાપોથી નોંધ"),
    "custom_field": ("Custom field", "વધારાનું ક્ષેત્ર"),
    "form_definition": ("Form", "ફોર્મ"),
    "form_submission": ("Form submission", "ભરેલું ફોર્મ"),
    "formula_definition": ("Formula", "સૂત્ર"),
    "document_template": ("Document template", "દસ્તાવેજ નમૂનો"),
    "rule_pack": ("Pension rule pack", "પેન્શન નિયમ સંગ્રહ"),
    "pension_case": ("Pension case", "પેન્શન કેસ"),
    "leave_policy": ("Leave policy", "રજા નીતિ"),
    "leave_application": ("Leave application", "રજા અરજી"),
    "leave_adjustment": ("Leave adjustment", "રજા સમાયોજન"),
    # school registers
    "student_enrolment": ("Class enrolment", "વર્ગ પ્રવેશ"),
    "promotion_batch": ("Promotion batch", "વર્ગ બઢતી"),
    "stock_item": ("Stock item", "સ્ટોક વસ્તુ"),
    "stock_entry": ("Stock entry", "સ્ટોક નોંધ"),
    "stock_verification": ("Stock verification", "સ્ટોક ચકાસણી"),
    "library_book": ("Library book", "પુસ્તક"),
    "library_loan": ("Library issue", "પુસ્તક આપ-લે"),
    "grant": ("Grant", "ગ્રાન્ટ"),
    "grant_expense": ("Grant expenditure", "ગ્રાન્ટ ખર્ચ"),
    "inspection": ("Inspection", "નિરીક્ષણ"),
    "inspection_point": ("Inspection point", "નિરીક્ષણ મુદ્દો"),
}

# Gujarati labels for common non-catalogue fields (catalogue fields use CATALOG).
FIELD_GU = {
    "name_en": "નામ (અંગ્રેજી)",
    "name_gu": "નામ (ગુજરાતી)",
    "status": "સ્થિતિ",
    "leave_type": "રજાનો પ્રકાર",
    "from_date": "તારીખથી",
    "to_date": "તારીખ સુધી",
    "days": "દિવસો",
    "reason": "કારણ",
    "event_type": "નોંધનો પ્રકાર",
    "effective_date": "અમલ તારીખ",
    "end_date": "અંત તારીખ",
    "order_number": "હુકમ નંબર",
    "order_date": "હુકમ તારીખ",
    "issuing_authority": "હુકમ કરનાર અધિકારી",
    "remarks": "નોંધ",
    "kind": "પ્રકાર",
    "on_date": "તારીખ",
    "title_en": "શીર્ષક (અંગ્રેજી)",
    "title_gu": "શીર્ષક (ગુજરાતી)",
    "key": "કી",
    "district": "જિલ્લો",
    "taluka": "તાલુકો",
    "udise_code": "યુ-ડાયસ કોડ",
    "retirement_date": "નિવૃત્તિ તારીખ",
    "decided_at": "નિર્ણય સમય",
    "effective_from": "અમલ તારીખથી",
}

OPS = Literal[
    "eq",
    "ne",
    "lt",
    "lte",
    "gt",
    "gte",
    "between",
    "in",
    "not_in",
    "contains",
    "starts_with",
    "is_empty",
    "not_empty",
    "relative",
]
AGG_FNS = Literal["count", "sum", "avg", "min", "max"]
RELATIVE_PERIODS = [
    "today",
    "yesterday",
    "tomorrow",
    "this_week",
    "last_week",
    "this_month",
    "last_month",
    "next_month",
    "this_year",
    "last_year",
    "next_year",
    "this_fy",
    "last_fy",
    "next_fy",
    "last_7_days",
    "last_30_days",
    "last_90_days",
    "next_30_days",
    "next_90_days",
    "next_365_days",
]


# ----------------------------------------------------------------- schema --
class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReportColumn(_Strict):
    field: str = Field(pattern=PATH_PATTERN)
    label_en: str | None = Field(None, max_length=200)
    label_gu: str | None = Field(None, max_length=200)


class ReportFilter(_Strict):
    field: str = Field(pattern=PATH_PATTERN)
    op: OPS = "eq"
    value: Any = None
    value2: Any = None
    # Name of a run-time parameter that supplies the value (e.g. a date range picked when running).
    param: str | None = Field(None, pattern=r"^[a-z_][a-z0-9_]{0,40}$")
    label_en: str | None = Field(None, max_length=200)
    label_gu: str | None = Field(None, max_length=200)

    @field_validator("value", "value2")
    @classmethod
    def _scalar(cls, v):
        return _check_value(v)


class ReportAggregate(_Strict):
    fn: AGG_FNS
    field: str | None = Field(None, pattern=PATH_PATTERN)
    label_en: str | None = Field(None, max_length=200)
    label_gu: str | None = Field(None, max_length=200)

    @property
    def key(self) -> str:
        return self.fn if self.field is None else f"{self.fn}__{self.field.replace('.', '__')}"

    @model_validator(mode="after")
    def _field_needed(self):
        if self.fn != "count" and self.field is None:
            raise ValueError(f"{self.fn} needs a field")
        return self


class ReportSort(_Strict):
    field: str = Field(max_length=200)  # a field path or an aggregate key
    direction: Literal["asc", "desc"] = "asc"


class ReportChart(_Strict):
    type: Literal["bar", "line", "pie"] = "bar"
    aggregate: str | None = Field(None, max_length=200)  # aggregate key; default: all (pie: the first)


class ReportQuery(_Strict):
    entity: str = Field(max_length=40)
    columns: list[ReportColumn] = Field(default_factory=list, max_length=40)
    filters: list[ReportFilter] = Field(default_factory=list, max_length=30)
    match: Literal["all", "any"] = "all"
    group_by: list[str] = Field(default_factory=list, max_length=3)
    aggregates: list[ReportAggregate] = Field(default_factory=list, max_length=10)
    sort: list[ReportSort] = Field(default_factory=list, max_length=5)
    limit: int = Field(500, ge=1, le=5000)
    chart: ReportChart | None = None

    @model_validator(mode="after")
    def _not_empty(self):
        if not (self.columns or self.group_by or self.aggregates):
            raise ValueError("choose at least one column, group or total")
        for g in self.group_by:
            if not _match_path(g):
                raise ValueError(f"invalid group field '{g}'")
        keys = [a.key for a in self.aggregates]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate aggregate")
        return self


def _match_path(s: str) -> bool:
    import re

    return bool(re.fullmatch(PATH_PATTERN, s))


def _check_value(v):
    scalar = (str, int, float, Decimal, bool, type(None))
    if isinstance(v, list):
        if len(v) > 500 or not all(isinstance(x, scalar) and not isinstance(x, list) for x in v):
            raise ValueError("a list of at most 500 plain values is allowed")
        return v
    if not isinstance(v, scalar):
        raise ValueError("value must be text, a number, a date, true/false or a list")
    if isinstance(v, str) and len(v) > 500:
        raise ValueError("value too long")
    return v


# ------------------------------------------------------------- field refs --
def column_kind(t) -> str | None:
    """Report type of a column; None for types that cannot be reported (JSON)."""
    if isinstance(t, TypeDecorator):
        t = t.impl
    if isinstance(t, JSON):
        return None
    if isinstance(t, Boolean):
        return "boolean"
    if isinstance(t, Numeric):
        return "decimal"
    if isinstance(t, Integer):
        return "number"
    if isinstance(t, DateTime):
        return "datetime"
    if isinstance(t, Date):
        return "date"
    if isinstance(t, Uuid):
        return "uuid"
    if isinstance(t, String):
        return "text"
    return None


def humanize(name: str) -> str:
    return name.replace("_", " ").capitalize()


def entity_label(entity: str) -> tuple[str, str]:
    return ENTITY_LABELS.get(entity, (humanize(entity), humanize(entity)))


def relations(spec: EntitySpec) -> dict[str, str]:
    """Foreign-key relations of an entity: {'employee': 'employee', 'school': 'school', 'form': ...}."""
    by_table = {s.model.__tablename__: name for name, s in ENTITIES.items()}
    out = {}
    for col in inspect(spec.model).columns:
        if col.key not in spec.fields or not col.key.endswith("_id"):
            continue
        for fk in col.foreign_keys:
            target = by_table.get(fk.column.table.name)
            if target:
                out[col.key[:-3]] = target
    return out


@dataclass(frozen=True)
class FieldRef:
    path: str
    relation: tuple[str, ...]
    entity: str
    name: str
    kind: str
    sensitive: bool
    label_en: str
    label_gu: str

    @property
    def display_type(self) -> str:
        meta = CATALOG.get(f"{self.entity}.{self.name}")
        if meta and meta.type == "currency":
            return "currency"
        return {"decimal": "decimal", "number": "number", "date": "date"}.get(self.kind, "text")


def field_label(entity: str, name: str) -> tuple[str, str]:
    meta = CATALOG.get(f"{entity}.{name}")
    if meta:
        return meta.label_en, meta.label_gu
    return humanize(name), FIELD_GU.get(name, humanize(name))


# --------------------------------------------------------------- compiler --
class Compiler:
    def __init__(self, svc: RecordService, query: ReportQuery):
        self.svc = svc
        self.q = query
        if query.entity in NOT_REPORTABLE or query.entity not in ENTITIES:
            raise ServiceError(f"Unknown entity '{query.entity}'", code="unknown_entity")
        self.spec = ENTITIES[query.entity]
        svc.actor.require(ENTITY_PERMISSIONS[query.entity][0])
        self.aliases: dict[tuple[str, ...], Any] = {(): self.spec.model}
        self.alias_entity: dict[tuple[str, ...], str] = {(): query.entity}
        self.sens_ok = svc.actor.can(SENSITIVE_PERMISSION)
        # resolve everything up front so an invalid definition fails before running
        self.columns = [self.resolve(c.field) for c in query.columns]
        self.groups = [self.resolve(g, usage="group") for g in query.group_by]
        self.aggs = []
        for a in query.aggregates:
            ref = self.resolve(a.field, usage="aggregate") if a.field else None
            if a.fn in ("sum", "avg") and ref.kind not in ("decimal", "number"):
                raise ServiceError(f"{a.fn} needs a number field: '{a.field}'", code="invalid_field")
            self.aggs.append((a, ref))
        self.filters = [(f, self.resolve(f.field, usage="filter")) for f in query.filters]
        agg_keys = {a.key for a in query.aggregates}
        self.sorts = []
        for s in query.sort:
            if s.field in agg_keys:
                if not self.groups:
                    raise ServiceError("Sorting by a total needs grouping", code="invalid_field")
                self.sorts.append((s, None))
                continue
            ref = self.resolve(s.field, usage="sort")
            # in a grouped report, sorting by a group orders the groups; any other field orders
            # the detail rows inside each group
            self.sorts.append((s, ref))

    # .................................................................
    def resolve(self, path: str, usage: str = "column") -> FieldRef:
        if not _match_path(path):
            raise ServiceError(f"Invalid field '{path}'", code="invalid_field")
        parts = path.split(".")
        rel, name = tuple(parts[:-1]), parts[-1]
        if len(rel) > MAX_RELATION_DEPTH:
            raise ServiceError(f"Invalid field '{path}'", code="invalid_field")
        entity = self.q.entity
        labels_en, labels_gu = [], []
        for i, r in enumerate(rel):
            target = relations(ENTITIES[entity]).get(r)
            if target is None or target in NOT_REPORTABLE:
                raise ServiceError(f"Unknown field '{path}'", code="invalid_field")
            if not self.svc.actor.can(ENTITY_PERMISSIONS[target][0]):
                raise Forbidden(f"Permission required: {ENTITY_PERMISSIONS[target][0]}")
            self._join(rel[: i + 1], target)
            entity = target
            en, gu = entity_label(target)
            labels_en.append(en)
            labels_gu.append(gu)
        spec = ENTITIES[entity]
        if name not in spec.fields:
            raise ServiceError(f"Unknown field '{path}'", code="invalid_field")
        kind = column_kind(spec.column_type(name))
        if kind is None:
            raise ServiceError(f"Field '{path}' cannot be used in reports", code="invalid_field")
        sensitive = name in spec.sensitive
        if sensitive and usage != "column":
            raise ServiceError(
                f"'{path}' is protected and can only be shown, not filtered, grouped, sorted or totalled",
                code="invalid_field",
            )
        en, gu = field_label(entity, name)
        return FieldRef(
            path=path,
            relation=rel,
            entity=entity,
            name=name,
            kind=kind,
            sensitive=sensitive,
            label_en=": ".join([*labels_en, en]),
            label_gu=": ".join([*labels_gu, gu]),
        )

    def _join(self, rel: tuple[str, ...], target: str) -> None:
        if rel not in self.aliases:
            self.aliases[rel] = aliased(ENTITIES[target].model, name="r_" + "_".join(rel))
            self.alias_entity[rel] = target

    def attr(self, ref: FieldRef):
        return getattr(self.aliases[ref.relation], ref.name)

    # .................................................................
    def statement(self, params: dict, today: dt.date):
        svc = self.svc
        model = self.spec.model
        stmt = svc.query(self.q.entity)  # tenant scope, read permission, soft delete, employee school scope
        stmt = self._school_scope(stmt, model)
        for rel in sorted((r for r in self.aliases if r), key=len):
            parent = self.aliases[rel[:-1]]
            alias = self.aliases[rel]
            fk = getattr(parent, rel[-1] + "_id")
            # a joined row the reader may not see (other school, private) shows as empty
            hidden = svc.row_filter(self.alias_entity[rel], alias)
            stmt = stmt.outerjoin(alias, and_(alias.id == fk, alias.deleted_at.is_(None), *hidden)).add_columns(alias)
        conds = [self._condition(f, ref, params, today) for f, ref in self.filters]
        conds = [c for c in conds if c is not None]
        if conds:
            stmt = stmt.where(and_(*conds) if self.q.match == "all" else or_(*conds))
        group_paths = {g.path for g in self.groups}
        ordered = False
        for s, ref in self.sorts:
            if ref is None or ref.path in group_paths:
                continue
            col = self.attr(ref)
            stmt = stmt.order_by(col.desc() if s.direction == "desc" else col.asc())
            ordered = True
        if not ordered:  # stable default: the first column that can be sorted
            first = next((r for r in self.columns if not r.sensitive), None)
            if first is not None:
                stmt = stmt.order_by(self.attr(first).asc())
        stmt = stmt.order_by(model.id)
        return stmt

    def _school_scope(self, stmt, model):
        ids = self.svc.actor.school_ids
        if ids is None:
            return stmt
        uids = [uuid.UUID(str(x)) for x in ids]
        if model is School:
            stmt = stmt.where(School.id.in_(uids))
        elif model is not Employee and "school_id" in self.spec.fields:
            stmt = stmt.where(model.school_id.in_(uids))
        if "employee_id" in self.spec.fields:
            in_scope = select(Employee.id).where(Employee.school_id.in_(uids))
            stmt = stmt.where(model.employee_id.in_(in_scope))
        return stmt

    def _condition(self, f: ReportFilter, ref: FieldRef, params: dict, today: dt.date):
        col = self.attr(ref)
        value, value2 = f.value, f.value2
        if f.param:
            if f.param in params:
                supplied = _check_value(params[f.param])
                if f.op == "between" and isinstance(supplied, list):
                    if len(supplied) != 2:
                        raise ServiceError(f"Parameter '{f.param}' needs two values", code="invalid_value")
                    value, value2 = supplied
                else:
                    value = supplied
            elif value is None and f.op not in NO_VALUE_OPS:
                raise ServiceError(f"Parameter '{f.param}' is required", code="missing_parameter")
        if f.op == "is_empty":
            return or_(col.is_(None), col == "") if ref.kind == "text" else col.is_(None)
        if f.op == "not_empty":
            return and_(col.is_not(None), col != "") if ref.kind == "text" else col.is_not(None)
        if f.op == "relative":
            if ref.kind not in ("date", "datetime"):
                raise ServiceError(f"Relative dates need a date field: '{ref.path}'", code="invalid_value")
            if value not in RELATIVE_PERIODS:
                raise ServiceError(f"Unknown period '{value}'", code="invalid_value")
            start, end = relative_range(value, today)
            return self._date_between(ref, col, start, end)
        if f.op in ("contains", "starts_with"):
            if ref.kind != "text":
                raise ServiceError(f"'{f.op}' needs a text field: '{ref.path}'", code="invalid_value")
            if value is None or value == "":
                raise ServiceError("A value is required", code="invalid_value")
            text = _escape_like(str(value))
            pattern = f"%{text}%" if f.op == "contains" else f"{text}%"
            return col.ilike(pattern, escape="\\")
        if f.op in ("in", "not_in"):
            items = value if isinstance(value, list) else [value]
            vals = [convert(ref, v) for v in items if v is not None]
            if not vals:
                raise ServiceError("A list of values is required", code="invalid_value")
            return col.in_(vals) if f.op == "in" else or_(col.not_in(vals), col.is_(None))
        if value is None:
            raise ServiceError(f"A value is required for '{ref.path}'", code="invalid_value")
        if isinstance(value, list):
            raise ServiceError("Only 'in' and 'not in' accept a list", code="invalid_value")
        if f.op == "between":
            if value2 is None:
                raise ServiceError("'between' needs two values", code="invalid_value")
            if ref.kind == "datetime":
                return self._date_between(ref, col, convert_date(value), convert_date(value2))
            return col.between(convert(ref, value), convert(ref, value2))
        v = convert(ref, value)
        if ref.kind == "datetime" and isinstance(v, dt.date) and not isinstance(v, dt.datetime):
            v = dt.datetime.combine(v, dt.time.min, tzinfo=dt.UTC)
        return {
            "eq": lambda: col == v,
            "ne": lambda: or_(col != v, col.is_(None)),
            "lt": lambda: col < v,
            "lte": lambda: col <= v,
            "gt": lambda: col > v,
            "gte": lambda: col >= v,
        }[f.op]()

    @staticmethod
    def _date_between(ref: FieldRef, col, start: dt.date, end: dt.date):
        if ref.kind == "datetime":
            lo = dt.datetime.combine(start, dt.time.min, tzinfo=dt.UTC)
            hi = dt.datetime.combine(end + dt.timedelta(days=1), dt.time.min, tzinfo=dt.UTC)
            return and_(col >= lo, col < hi)
        return col.between(start, end)


def _escape_like(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def convert_date(v) -> dt.date:
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except ValueError as exc:
        raise ServiceError(f"Invalid date '{v}'", code="invalid_value") from exc


def convert(ref: FieldRef, v):
    try:
        if ref.kind == "decimal":
            if isinstance(v, bool):
                raise ValueError
            return Decimal(str(v))
        if ref.kind == "number":
            if isinstance(v, bool) or (isinstance(v, float) and not v.is_integer()):
                raise ValueError
            return int(str(v)) if not isinstance(v, float) else int(v)
        if ref.kind == "date":
            return convert_date(v)
        if ref.kind == "datetime":
            s = str(v)
            return dt.datetime.fromisoformat(s) if len(s) > 10 else convert_date(s)
        if ref.kind == "uuid":
            return uuid.UUID(str(v))
        if ref.kind == "boolean":
            if isinstance(v, bool):
                return v
            if str(v).lower() in ("true", "1", "yes"):
                return True
            if str(v).lower() in ("false", "0", "no"):
                return False
            raise ValueError
        return str(v)
    except ServiceError:
        raise
    except (ValueError, TypeError, InvalidOperation) as exc:
        raise ServiceError(f"Invalid value '{v}' for '{ref.path}'", code="invalid_value") from exc


def _month_range(y: int, m: int) -> tuple[dt.date, dt.date]:
    return dt.date(y, m, 1), dt.date(y, m, calendar.monthrange(y, m)[1])


def relative_range(period: str, today: dt.date) -> tuple[dt.date, dt.date]:
    """Inclusive date range for a named period. Financial year = April–March (India)."""
    d = dt.timedelta
    y, m = today.year, today.month
    fy = y if m >= 4 else y - 1
    match period:
        case "today":
            return today, today
        case "yesterday":
            return today - d(1), today - d(1)
        case "tomorrow":
            return today + d(1), today + d(1)
        case "this_week":
            start = today - d(today.weekday())
            return start, start + d(6)
        case "last_week":
            start = today - d(today.weekday() + 7)
            return start, start + d(6)
        case "this_month":
            return _month_range(y, m)
        case "last_month":
            return _month_range(y - 1, 12) if m == 1 else _month_range(y, m - 1)
        case "next_month":
            return _month_range(y + 1, 1) if m == 12 else _month_range(y, m + 1)
        case "this_year":
            return dt.date(y, 1, 1), dt.date(y, 12, 31)
        case "last_year":
            return dt.date(y - 1, 1, 1), dt.date(y - 1, 12, 31)
        case "next_year":
            return dt.date(y + 1, 1, 1), dt.date(y + 1, 12, 31)
        case "this_fy":
            return dt.date(fy, 4, 1), dt.date(fy + 1, 3, 31)
        case "last_fy":
            return dt.date(fy - 1, 4, 1), dt.date(fy, 3, 31)
        case "next_fy":
            return dt.date(fy + 1, 4, 1), dt.date(fy + 2, 3, 31)
    n = int(period.split("_")[1])
    if period.startswith("last_"):
        return today - d(n - 1), today
    return today, today + d(n)


# -------------------------------------------------------------- execution --
def _aggregate(fn: str, ref: FieldRef | None, records: list[dict]):
    if fn == "count":
        if ref is None:
            return len(records)
        return sum(1 for r in records if r[ref.path] is not None)
    values = [r[ref.path] for r in records if r[ref.path] is not None]
    if fn in ("sum", "avg"):
        nums = [Decimal(v) if not isinstance(v, Decimal) else v for v in values]
        total = sum(nums, Decimal(0))
        if fn == "sum":
            return total
        return (total / len(nums)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if nums else None
    if not values:
        return None
    return min(values) if fn == "min" else max(values)


def _sorted(items: list, getter, desc: bool) -> list:
    """Stable sort with empty values last in both directions."""
    present = [i for i in items if getter(i) is not None]
    missing = [i for i in items if getter(i) is None]
    present.sort(key=getter, reverse=desc)
    return present + missing


def _agg_type(fn: str, ref: FieldRef | None) -> str:
    if fn == "count":
        return "number"
    if fn == "avg":
        return "currency" if ref.display_type == "currency" else "decimal"
    if fn == "sum":
        return ref.display_type if ref.kind == "decimal" else "number"
    return ref.display_type


def _agg_label(a: ReportAggregate, ref: FieldRef | None) -> tuple[str, str]:
    names = {
        "count": ("Count", "સંખ્યા"),
        "sum": ("Total", "કુલ"),
        "avg": ("Average", "સરેરાશ"),
        "min": ("Minimum", "ન્યૂનતમ"),
        "max": ("Maximum", "મહત્તમ"),
    }
    en, gu = names[a.fn]
    if ref is not None:
        en, gu = f"{en} {ref.label_en}", f"{gu} {ref.label_gu}"
    return a.label_en or en, a.label_gu or gu


def run_report(
    svc: RecordService, query: ReportQuery, params: dict | None = None, today: dt.date | None = None
) -> dict:
    c = Compiler(svc, query)
    today = today or dt.date.today()
    stmt = c.statement(params or {}, today)
    result = svc.s.execute(stmt.limit(MAX_SCAN + 1)).all()
    if len(result) > MAX_SCAN:
        raise ServiceError(
            f"More than {MAX_SCAN} records match; add filters to narrow the report", code="too_many_rows"
        )
    rel_index = {rel: i for i, rel in enumerate(sorted((r for r in c.aliases if r), key=len), start=1)}
    needed = {r.path: r for r in [*c.columns, *c.groups, *(ref for _, ref in c.aggs if ref)]}

    def value_of(row, ref: FieldRef):
        obj = row[0] if not ref.relation else row[rel_index[ref.relation]]
        return None if obj is None else getattr(obj, ref.name)

    records = [{p: value_of(row, ref) for p, ref in needed.items()} for row in result]

    def show(ref: FieldRef, v):
        if ref.sensitive and not c.sens_ok:
            return crypto.mask(v) if isinstance(v, str) else v
        return to_json(v)

    def detail(rec: dict) -> dict:
        return {ref.path: show(ref, rec[ref.path]) for ref in c.columns}

    def totals(recs: list[dict]) -> dict:
        return {a.key: to_json(_aggregate(a.fn, ref, recs)) for a, ref in c.aggs}

    columns = [
        {
            "key": ref.path,
            "label_en": col.label_en or ref.label_en,
            "label_gu": col.label_gu or ref.label_gu,
            "type": ref.display_type,
            "sensitive": ref.sensitive,
            "masked": ref.sensitive and not c.sens_ok,
        }
        for col, ref in zip(query.columns, c.columns, strict=True)
    ]
    group_columns = [
        {"key": g.path, "label_en": g.label_en, "label_gu": g.label_gu, "type": g.display_type} for g in c.groups
    ]
    aggregate_columns = []
    for a, ref in c.aggs:
        en, gu = _agg_label(a, ref)
        aggregate_columns.append(
            {"key": a.key, "fn": a.fn, "field": a.field, "label_en": en, "label_gu": gu, "type": _agg_type(a.fn, ref)}
        )
    out: dict = {
        "entity": query.entity,
        "entity_label_en": entity_label(query.entity)[0],
        "entity_label_gu": entity_label(query.entity)[1],
        "columns": columns,
        "group_columns": group_columns,
        "aggregate_columns": aggregate_columns,
        "total_rows": len(records),
        "grand_total": totals(records) if c.aggs else None,
        "rows": [],
        "groups": [],
        "chart": None,
        "truncated": False,
        "as_of": today.isoformat(),
    }
    if not c.groups:
        out["rows"] = [detail(r) for r in records[: query.limit]]
        out["truncated"] = len(records) > query.limit
        return out

    buckets: dict[tuple, list[dict]] = {}
    for r in records:
        buckets.setdefault(tuple(r[g.path] for g in c.groups), []).append(r)
    groups = []
    for key, recs in buckets.items():
        agg_raw = {a.key: _aggregate(a.fn, ref, recs) for a, ref in c.aggs}
        groups.append({"key": key, "recs": recs, "raw": agg_raw})
    groups.sort(key=lambda g: tuple((v is None, v) for v in g["key"]))
    group_paths = [g.path for g in c.groups]
    for s, ref in reversed(c.sorts):
        if ref is not None and ref.path not in group_paths:
            continue
        if ref is None:
            groups = _sorted(groups, lambda g, k=s.field: g["raw"][k], s.direction == "desc")
        else:
            i = group_paths.index(ref.path)
            groups = _sorted(groups, lambda g, i=i: g["key"][i], s.direction == "desc")
    budget = query.limit
    for g in groups[: query.limit]:
        rows = []
        if c.columns and budget > 0:
            rows = [detail(r) for r in g["recs"][:budget]]
            budget -= len(rows)
        keys = {gc.path: to_json(v) for gc, v in zip(c.groups, g["key"], strict=True)}
        out["groups"].append(
            {
                "key": keys,
                "label": " / ".join("—" if v is None else str(v) for v in keys.values()),
                "count": len(g["recs"]),
                "aggregates": {k: to_json(v) for k, v in g["raw"].items()},
                "rows": rows,
            }
        )
        # summary row per group (group values + totals) for tables and exports
        out["rows"].append({**keys, **{k: to_json(v) for k, v in g["raw"].items()}})
    out["truncated"] = len(groups) > query.limit or (bool(c.columns) and budget <= 0 and len(records) > query.limit)
    out["chart"] = chart_series(query, out)
    return out


def chart_series(query: ReportQuery, out: dict) -> dict | None:
    numeric = [a for a in out["aggregate_columns"] if a["type"] in ("number", "decimal", "currency")]
    if not numeric or not out["groups"]:
        return None
    kind = query.chart.type if query.chart else "bar"
    wanted = query.chart.aggregate if query.chart else None
    chosen = [a for a in numeric if a["key"] == wanted] if wanted else numeric
    if not chosen:
        chosen = numeric
    if kind == "pie":
        chosen = chosen[:1]
    return {
        "type": kind,
        "labels": [g["label"] for g in out["groups"]],
        "series": [
            {
                "key": a["key"],
                "label_en": a["label_en"],
                "label_gu": a["label_gu"],
                "data": [g["aggregates"][a["key"]] for g in out["groups"]],
            }
            for a in chosen
        ],
    }


def describe_fields(svc: RecordService, entity: str) -> list[dict]:
    """Fields the builder may offer for an entity, including one/two-level relations."""
    out = []

    def walk(ent: str, prefix: tuple[str, ...], labels: tuple[tuple[str, str], ...]):
        spec = ENTITIES[ent]
        for name in spec.fields:
            kind = column_kind(spec.column_type(name))
            if kind is None:
                continue
            en, gu = field_label(ent, name)
            sensitive = name in spec.sensitive
            out.append(
                {
                    "path": ".".join([*prefix, name]),
                    "entity": ent,
                    "label_en": ": ".join([*(x[0] for x in labels), en]),
                    "label_gu": ": ".join([*(x[1] for x in labels), gu]),
                    "kind": kind,
                    "type": FieldRef("", (), ent, name, kind, sensitive, "", "").display_type,
                    "sensitive": sensitive,
                    "filterable": not sensitive,
                    "aggregatable": not sensitive and kind in ("decimal", "number"),
                }
            )
        if len(prefix) >= MAX_RELATION_DEPTH:
            return
        for rel, target in relations(spec).items():
            if target in NOT_REPORTABLE or not svc.actor.can(ENTITY_PERMISSIONS[target][0]):
                continue
            walk(target, (*prefix, rel), (*labels, entity_label(target)))

    walk(entity, (), ())
    return out


def reportable_entities(svc: RecordService) -> list[dict]:
    out = []
    for name in ENTITIES:
        if name in NOT_REPORTABLE or not svc.actor.can(ENTITY_PERMISSIONS[name][0]):
            continue
        en, gu = entity_label(name)
        out.append({"entity": name, "label_en": en, "label_gu": gu})
    return out
