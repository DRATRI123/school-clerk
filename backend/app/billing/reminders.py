"""Renewal reminders as in-app notifications (the workflow notifications model and notifier).

:func:`send_renewal_reminders` is meant for a scheduler (cron / systemd timer); the CLI is
``python -m app.billing.remind``. For each trial or active subscription it picks the most
urgent threshold from the pack's ``reminder_days_before`` (7 and 1 days, VERIFY) that the
remaining days have reached, and notifies every member who holds ``billing.manage`` in each
of the tenant's workspaces. A ``billing_reminders`` row (unique per subscription, period end
and threshold) makes each reminder go out once, however often the job runs.
"""

from __future__ import annotations

import datetime as dt
import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.db import utcnow
from app.core.permissions import role_permissions
from app.models import BillingReminder, CustomRole, Membership, Subscription, SubscriptionStatus, Workspace
from app.sync.service import Actor, RecordService
from app.workflow.engine import ENGINE_PERMISSION
from app.workflow.notify import Message, dispatch

from .service import aware, ist_date, load_pack

log = logging.getLogger("scp.billing.remind")


def due_threshold(days_left: int, thresholds: list[int]) -> int | None:
    """Smallest threshold the remaining days have reached (None before the first one)."""
    reached = [t for t in thresholds if 0 <= days_left <= t]
    return min(reached) if reached else None


def _texts(sub: Subscription, days: int, end: dt.date) -> tuple[str, str]:
    when = end.strftime("%d/%m/%Y")
    what_en = "trial" if sub.status == SubscriptionStatus.trial else "subscription"
    what_gu = "અજમાયશ" if sub.status == SubscriptionStatus.trial else "સબ્સ્ક્રિપ્શન"
    if days <= 1:
        return (
            f"Your {what_en} ends on {when} (tomorrow or today). Renew to keep editing.",
            f"આપનું {what_gu} {when}ના રોજ પૂરું થાય છે. ફેરફાર ચાલુ રાખવા નવીકરણ કરો.",
        )
    return (
        f"Your {what_en} ends on {when} ({days} days left). Renew under Settings → Subscription & billing.",
        f"આપનું {what_gu} {when}ના રોજ પૂરું થાય છે ({days} દિવસ બાકી). સેટિંગ્સ → સબ્સ્ક્રિપ્શન અને બિલિંગમાં નવીકરણ કરો.",
    )


def _billing_users(db: Session, tenant_id, workspace_id) -> list:
    custom = {r.key: r.permissions for r in db.scalars(select(CustomRole).where(CustomRole.tenant_id == tenant_id))}
    rows = db.scalars(
        select(Membership).where(Membership.workspace_id == workspace_id, Membership.active.is_(True))
    ).all()
    return [m.user_id for m in rows if "billing.manage" in role_permissions(m.role, custom)]


def send_renewal_reminders(factory: sessionmaker, now: dt.datetime | None = None, mode: str = "cloud") -> int:
    """Create due reminders for every tenant. Returns the number of notifications created."""
    now = now or utcnow()
    thresholds = [int(t) for t in load_pack()["reminder_days_before"]]
    with factory() as s:
        s.info["bypass_tenant"] = True
        subs = s.scalars(
            select(Subscription).where(Subscription.status.in_([SubscriptionStatus.trial, SubscriptionStatus.active]))
        ).all()
        latest: dict = {}
        for sub in subs:  # one live subscription per tenant: the newest
            cur = latest.get(sub.tenant_id)
            if cur is None or aware(sub.created_at) > aware(cur.created_at):
                latest[sub.tenant_id] = sub
        jobs = []
        for sub in latest.values():
            end = aware(sub.current_period_end)
            if end <= now:
                continue
            days_left = (ist_date(end) - ist_date(now)).days
            t = due_threshold(days_left, thresholds)
            if t is None:
                continue
            wss = s.scalars(select(Workspace.id).where(Workspace.tenant_id == sub.tenant_id)).all()
            jobs.append((sub.id, sub.tenant_id, ist_date(end), t, days_left, list(wss)))
    created = 0
    for sub_id, tenant_id, end_date, threshold, days_left, workspaces in jobs:
        created += _send_one(factory, sub_id, tenant_id, end_date, threshold, days_left, workspaces, now, mode)
    return created


def _send_one(factory, sub_id, tenant_id, end_date, threshold, days_left, workspaces, now, mode) -> int:
    with factory() as s:
        s.info.update(bypass_tenant=False, tenant_id=tenant_id, workspace_id=None)
        if s.scalars(
            select(BillingReminder).where(
                BillingReminder.subscription_id == sub_id,
                BillingReminder.period_end == end_date,
                BillingReminder.days_before == threshold,
            )
        ).first():
            return 0
        sub = s.get(Subscription, sub_id)
        mark = BillingReminder(
            tenant_id=tenant_id, subscription_id=sub_id, period_end=end_date, days_before=threshold, sent_at=now
        )
        s.add(mark)
        try:
            s.flush()
        except IntegrityError:  # another run got here first
            s.rollback()
            return 0
        title_en, title_gu = _texts(sub, days_left, end_date)
        sent = []
        for wid in workspaces:
            s.info["workspace_id"] = wid
            svc = RecordService(s, Actor(user_id=None, permissions=frozenset({ENGINE_PERMISSION})), mode)
            for uid in dict.fromkeys(_billing_users(s, tenant_id, wid)):
                svc.create(
                    "notification",
                    {
                        "user_id": str(uid),
                        "kind": "billing_renewal",
                        "title_en": title_en,
                        "title_gu": title_gu,
                        "link": "/settings/billing/",
                        "entity": "subscription",
                        "record_id": str(sub_id),
                    },
                )
                sent.append(uid)
        mark.recipients = len(sent)
        s.commit()
    for uid in sent:
        dispatch(Message(uid, "billing_renewal", title_en, title_gu, "/settings/billing/"))
    log.info("renewal reminder tenant=%s days_before=%s recipients=%s", tenant_id, threshold, len(sent))
    return len(sent)
