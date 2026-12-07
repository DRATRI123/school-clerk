"""Which record types can go through a workflow, and what happens when they are decided.

Each entity type registers a :class:`WorkflowTarget`. The engine uses it to read the
record's fields for step conditions, to link tasks and notifications back to the
record, and to call completion hooks:

* ``on_start(ctx, record)``     the record was submitted (or resubmitted)
* ``on_returned(ctx, record)``  the record was sent back to the submitter
* ``on_decided(ctx, record, outcome)``  final ``"approved"`` or ``"rejected"``

Hooks run inside the same transaction as the decision and with the acting user's own
permissions, so a hook that cannot write the record fails the whole action.

Plugging in another module (e.g. leave): in that module, call

    register(WorkflowTarget("leave_application", ..., on_decided=my_hook))

which replaces the placeholder registered below. The existing leave and service-book
approval endpoints are not changed by this module; until a hook is registered a
workflow over those records only records the decision (instance + audit) and leaves
the record itself untouched.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import inspect

from app.models import Employee, FormDefinition
from app.sync.registry import SYSTEM_FIELDS

Hook = Callable[..., None]


@dataclass
class WorkflowTarget:
    entity: str
    label_en: str
    label_gu: str
    # frontend link for the record (static export: ids in the query string)
    link: Callable[[object], str]
    on_start: Hook | None = None
    on_returned: Hook | None = None
    on_decided: Hook | None = None
    # extra condition facts beyond the record's columns
    extra_facts: Callable[[object, object], dict] | None = None
    # False when facts are open-ended (form values), so conditions cannot be checked statically
    static_fields: bool = True

    def facts(self, ctx, obj) -> dict:
        out: dict = {}
        for c in inspect(type(obj)).column_attrs:
            if c.key in SYSTEM_FIELDS - {"id"}:
                continue
            out[c.key] = _fact(getattr(obj, c.key))
        if self.extra_facts:
            out.update(self.extra_facts(ctx, obj))
        return out

    def known_fields(self, model) -> set[str] | None:
        if not self.static_fields:
            return None
        keys = {c.key for c in inspect(model).column_attrs if c.key not in SYSTEM_FIELDS - {"id"}}
        # JSON columns may be addressed with a path (details.from_school)
        return keys | {f"{k}.*" for k in keys}

    def describe(self, ctx, obj) -> tuple[str, str]:
        return self.label_en, self.label_gu


def _fact(v):
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (Decimal, dt.date, str, int, bool, dict, list)) or v is None:
        return v
    return str(v)


def school_of(ctx, obj) -> uuid.UUID | None:
    """The school a record belongs to: its own school_id, else its employee's."""
    sid = getattr(obj, "school_id", None)
    if sid is None and getattr(obj, "employee_id", None):
        emp = ctx.db.get(Employee, obj.employee_id)
        sid = emp.school_id if emp else None
    return sid


TARGETS: dict[str, WorkflowTarget] = {}


def register(target: WorkflowTarget) -> None:
    TARGETS[target.entity] = target


def get_target(entity: str) -> WorkflowTarget | None:
    return TARGETS.get(entity)


# ------------------------------------------------------------ form submission
def _form_facts(ctx, obj) -> dict:
    """Form values and computed values are addressable directly (``amount > 5000``)."""
    vals = {**(obj.values or {}), **(obj.computed or {})}
    return {k: v for k, v in vals.items() if k not in ("status", "id")}


def _form_status(status: str) -> Hook:
    def hook(ctx, obj, *_):
        ctx.records.update("form_submission", obj.id, {"status": status})

    return hook


class _FormTarget(WorkflowTarget):
    def describe(self, ctx, obj) -> tuple[str, str]:
        fd = ctx.db.get(FormDefinition, obj.form_id)
        if fd is None:
            return self.label_en, self.label_gu
        return f"{self.label_en}: {fd.title_en}", f"{self.label_gu}: {fd.title_gu or fd.title_en}"


register(
    _FormTarget(
        "form_submission",
        "Form submission",
        "ફોર્મ રજૂઆત",
        link=lambda o: "/forms/",
        on_start=_form_status("submitted"),
        on_returned=_form_status("returned"),
        on_decided=lambda ctx, obj, outcome: ctx.records.update("form_submission", obj.id, {"status": outcome}),
        extra_facts=_form_facts,
        static_fields=False,
    )
)

# ---------------------------------------- placeholders for other modules' hooks
register(
    WorkflowTarget(
        "leave_application", "Leave application", "રજા અરજી", link=lambda o: f"/leave/employee/?id={o.employee_id}"
    )
)
register(
    WorkflowTarget(
        "service_event", "Service book entry", "સેવાપોથી નોંધ", link=lambda o: f"/employees/view/?id={o.employee_id}"
    )
)
register(WorkflowTarget("pension_case", "Pension case", "પેન્શન કેસ", link=lambda o: f"/pension/case/?id={o.id}"))
