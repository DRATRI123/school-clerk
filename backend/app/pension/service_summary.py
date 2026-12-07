"""Summarise an employee's service book for qualifying-service rules."""

from __future__ import annotations

import datetime as dt

from app.models import Employee, ServiceEvent

from .rules import ServiceConfig

APPOINTMENT_TYPES = ("appointment", "joining")


def _matches(ev: ServiceEvent, patterns: set[str]) -> bool:
    details = ev.details or {}
    if details.get("qualifying") is False:
        return True
    if ev.event_type in patterns:
        return True
    sub = details.get("leave_type") or details.get("type")
    return bool(sub) and f"{ev.event_type}:{str(sub).lower()}" in patterns


def service_summary(session, employee: Employee, cfg: ServiceConfig, records_query) -> dict:
    """Service-book facts in the ``service`` namespace of the pension formulas.

    ``records_query`` is RecordService.query("service_event") so permission and
    tenant scoping are applied exactly as for any other read.
    """
    events = session.scalars(
        records_query.where(ServiceEvent.employee_id == employee.id).order_by(ServiceEvent.effective_date)
    ).all()
    patterns = {p.lower() for p in cfg.non_qualifying_events}
    counted = [e for e in events if cfg.count_unapproved_entries or e.status == "approved"]
    first_appt = next((e.effective_date for e in counted if e.event_type in APPOINTMENT_TYPES), None)
    non_q_days = 0
    periods = []
    for e in counted:
        if not _matches(e, patterns):
            continue
        end = e.end_date or e.effective_date
        days = (end - e.effective_date).days + 1
        if days > 0:
            non_q_days += days
            periods.append(
                {
                    "event_id": str(e.id),
                    "event_type": e.event_type,
                    "from": e.effective_date.isoformat(),
                    "to": end.isoformat(),
                    "days": days,
                }
            )
    return {
        "first_appointment_date": first_appt or employee.appointment_date or employee.joining_date,
        "non_qualifying_days": non_q_days,
        "non_qualifying_periods": len(periods),
        "pending_entries": sum(1 for e in events if e.status != "approved"),
        "last_event_date": events[-1].effective_date if events else None,
        "_periods": periods,
    }


def as_of(d) -> dt.date | None:
    if d is None or isinstance(d, dt.date):
        return d
    return dt.date.fromisoformat(str(d)[:10])
