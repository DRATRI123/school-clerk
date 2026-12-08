"""Completion hooks for leave applications, service-book entries and pension cases.

Each hook calls the *same* domain action as the direct endpoint, so balance checks,
service-book posting, maker-checker and document checks are identical on both paths:

* leave_application  approved -> ``api.leave.approve_application`` (balance check +
  service-book posting); rejected -> ``api.leave.reject_application``
* service_event      approved -> ``api.records.approve_service_event_action``;
  rejected -> status ``rejected``; sent back -> ``draft``; submitted -> ``submitted``
* pension_case       approved -> ``api.pension.verify_case_action`` (no calculation
  errors, no missing documents); rejected -> stays a draft (audited)

The approved workflow definition is the office's delegation of the decision to the
roles of its steps, so the hook runs with the acting user's permissions plus the
decision permission of the record type (``leave.approve``, ``service.approve``,
``pension.verify``) and the internal ``workflow.decide``. A failing hook (insufficient
balance, missing documents, ...) aborts the action: the task stays open.
"""

from __future__ import annotations

from app.api import leave as leave_api
from app.api import pension as pension_api
from app.api import records as records_api

from .gate import DECIDE_PERMISSION, with_permissions
from .targets import Decision, WorkflowTarget, register

LEAVE_PERMS = ("leave.read", "leave.write", "leave.approve", "employee.read", "service.read", "service.write")
SERVICE_PERMS = ("service.read", "service.write", "service.approve")
PENSION_PERMS = ("pension.read", "pension.write", "pension.verify", "employee.read", "service.read")


def _delegated(ctx, perms):
    return with_permissions(ctx, DECIDE_PERMISSION, *perms)


# ------------------------------------------------------------------- leave
def _leave_decided(ctx, record, outcome: str, decision: Decision) -> None:
    dctx = _delegated(ctx, LEAVE_PERMS)
    if outcome == "approved":
        leave_api.approve_application(dctx, record.id, decision.comment)
    else:
        leave_api.reject_application(dctx, record.id, decision.comment)


# ------------------------------------------------------------ service book
def _service_status(status: str):
    def hook(ctx, record, *_):
        if record.status != status:
            _delegated(ctx, SERVICE_PERMS).records.update("service_event", record.id, {"status": status})

    return hook


def _service_decided(ctx, record, outcome: str, decision: Decision) -> None:
    dctx = _delegated(ctx, SERVICE_PERMS)
    if outcome == "approved":
        records_api.approve_service_event_action(dctx, record.id)
    else:
        dctx.records.update("service_event", record.id, {"status": "rejected"})
        dctx.records.audit("service_event.reject", "service_event", record.id, {"note": decision.comment})


# ----------------------------------------------------------------- pension
def _pension_decided(ctx, record, outcome: str, decision: Decision) -> None:
    dctx = _delegated(ctx, PENSION_PERMS)
    if outcome == "approved":
        pension_api.verify_case_action(dctx, record.id)
    else:
        dctx.records.audit("pension_case.workflow_reject", "pension_case", record.id, {"note": decision.comment})


register(
    WorkflowTarget(
        "leave_application",
        "Leave application",
        "રજા અરજી",
        link=lambda o: f"/leave/employee/?id={o.employee_id}",
        on_decided=_leave_decided,
    )
)
register(
    WorkflowTarget(
        "service_event",
        "Service book entry",
        "સેવાપોથી નોંધ",
        link=lambda o: f"/employees/view/?id={o.employee_id}",
        on_start=_service_status("submitted"),
        on_returned=_service_status("draft"),
        on_decided=_service_decided,
    )
)
register(
    WorkflowTarget(
        "pension_case",
        "Pension case",
        "પેન્શન કેસ",
        link=lambda o: f"/pension/case/?id={o.id}",
        on_decided=_pension_decided,
    )
)
