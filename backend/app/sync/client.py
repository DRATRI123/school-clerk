"""Offline node synchronisation client (runs inside the desktop app's local backend).

One ``sync()`` run:

1. Ask the server about outbox entries parked in conflict; drop those an
   authorised user has resolved and adopt the server's resolved record.
2. Push pending outbox entries in batches. An entry is removed **only** after
   the server confirms it (``applied``/``merged``). Conflicts stay parked with
   the local data intact; rejected changes stay visible for the user.
3. Pull the server change feed from the stored cursor. Records with local
   unconfirmed changes are not overwritten.

Network failures leave everything queued and schedule a retry with
exponential backoff; nothing is reported as synchronised unless confirmed.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.db import scoped_session, utcnow
from app.models import OutboxEntry, SyncState

from .registry import ENTITIES, from_json, reveal

PUSH_BATCH = 100
MAX_BACKOFF_SECONDS = 15 * 60
HISTORY_LIMIT = 50


class TransportError(Exception):
    """Network unreachable, timeout, or server 5xx: safe to retry."""


class Transport(Protocol):
    def post(self, path: str, payload: dict) -> dict: ...
    def get(self, path: str, params: dict | None = None) -> dict: ...


class HttpTransport:
    def __init__(
        self, base_url: str, token: str, workspace_id: str, device_id: str, timeout: float = 30.0, client=None
    ):
        import httpx

        self._httpx = httpx
        self.client = client or httpx.Client(base_url=base_url, timeout=timeout)
        self.headers = {"Authorization": f"Bearer {token}", "X-Workspace-Id": workspace_id, "X-Device-Id": device_id}

    def _do(self, method: str, path: str, **kw) -> dict:
        try:
            r = self.client.request(method, path, headers=self.headers, **kw)
        except self._httpx.TransportError as exc:
            raise TransportError(str(exc)) from exc
        if r.status_code >= 500:
            raise TransportError(f"server error {r.status_code}")
        if r.status_code >= 400:
            raise RuntimeError(f"sync request failed ({r.status_code}): {r.text[:300]}")
        return r.json()

    def post(self, path, payload):
        return self._do("POST", path, json=payload)

    def get(self, path, params=None):
        return self._do("GET", path, params=params)


@dataclass
class SyncReport:
    ok: bool
    pushed: int = 0
    merged: int = 0
    conflicts: int = 0
    rejected: int = 0
    pulled: int = 0
    skipped_local_pending: int = 0
    resolved_conflicts: int = 0
    error: str | None = None
    started_at: str = field(default_factory=lambda: utcnow().isoformat())


def apply_remote(session: Session, entity: str, data: dict) -> None:
    """Write a server record into the local database without queueing it."""
    spec = ENTITIES[entity]
    rid = uuid.UUID(data["id"])
    obj = session.get(spec.model, rid)
    if obj is None:
        obj = spec.model(id=rid)
        session.add(obj)
    for f in spec.fields:
        if f in data:
            setattr(obj, f, from_json(spec, f, data[f]))
    obj.version = data["version"]
    obj.updated_at = dt.datetime.fromisoformat(data["updated_at"]) if data.get("updated_at") else utcnow()
    obj.deleted_at = dt.datetime.fromisoformat(data["deleted_at"]) if data.get("deleted_at") else None
    session.flush()


class SyncClient:
    def __init__(self, factory: sessionmaker, tenant_id: uuid.UUID, workspace_id: uuid.UUID, transport: Transport):
        self.factory = factory
        self.tenant_id = tenant_id
        self.workspace_id = workspace_id
        self.transport = transport

    def _session(self):
        return scoped_session(self.factory, tenant_id=self.tenant_id, workspace_id=self.workspace_id)

    def _state(self, s: Session) -> SyncState:
        st = s.scalars(select(SyncState)).first()
        if st is None:
            st = SyncState(pull_cursor=0, history=[])
            s.add(st)
            s.flush()
        return st

    def status(self) -> dict:
        with self._session() as s:
            st = self._state(s)
            entries = s.scalars(select(OutboxEntry)).all()
            return {
                "pending": sum(e.status in ("pending", "sending") for e in entries),
                "conflicts": sum(e.status == "conflict" for e in entries),
                "rejected": sum(e.status == "rejected" for e in entries),
                "cursor": st.pull_cursor,
                "last_success_at": st.last_success_at.isoformat() if st.last_success_at else None,
                "last_error": st.last_error,
                "state": "synced" if not entries and st.last_success_at else ("pending" if entries else "never"),
            }

    # ------------------------------------------------------------------
    def sync(self) -> SyncReport:
        report = SyncReport(ok=False)
        try:
            self._check_conflicts(report)
            self._push(report)
            self._pull(report)
            report.ok = True
        except TransportError as exc:
            report.error = f"offline: {exc}"
        except Exception as exc:  # keep the queue; surface the error to the UI
            report.error = str(exc)
        with self._session() as s:
            st = self._state(s)
            st.last_attempt_at = utcnow()
            if report.ok:
                st.last_success_at = st.last_attempt_at
                st.last_error = None
            else:
                st.last_error = report.error
            st.history = ([report.__dict__] + list(st.history or []))[:HISTORY_LIMIT]
        return report

    def _check_conflicts(self, report: SyncReport) -> None:
        with self._session() as s:
            parked = s.scalars(select(OutboxEntry).where(OutboxEntry.status == "conflict")).all()
            for e in parked:
                info = self.transport.get(f"/api/v1/sync/conflicts/{e.conflict_id}")
                if info.get("status") == "resolved":
                    if info.get("record"):
                        apply_remote(s, e.entity, info["record"])
                    s.delete(e)
                    report.resolved_conflicts += 1

    def _push(self, report: SyncReport) -> None:
        while True:
            with self._session() as s:
                now = utcnow()
                batch = [
                    e
                    for e in s.scalars(
                        select(OutboxEntry)
                        .where(OutboxEntry.status == "pending")
                        .order_by(OutboxEntry.created_at)
                        .limit(PUSH_BATCH)
                    ).all()
                    if e.next_attempt_at is None or _aware(e.next_attempt_at) <= now
                ]
                if not batch:
                    return
                for e in batch:
                    e.status = "sending"  # later local edits start a new entry
                payload = {
                    "changes": [
                        {
                            "change_id": str(e.id),
                            "entity": e.entity,
                            "record_id": str(e.record_id),
                            "op": e.op,
                            "base_version": e.base_version,
                            "fields": reveal(ENTITIES[e.entity], e.fields, include_sensitive=True),
                            "changed_fields": e.changed_fields,
                        }
                        for e in batch
                    ]
                }
                ids = [e.id for e in batch]
            try:
                response = self.transport.post("/api/v1/sync/push", payload)
            except Exception as exc:
                with self._session() as s:
                    for e in s.scalars(select(OutboxEntry).where(OutboxEntry.id.in_(ids))):
                        e.status = "pending"
                        e.attempts += 1
                        e.last_error = str(exc)
                        e.next_attempt_at = utcnow() + dt.timedelta(seconds=min(2**e.attempts * 5, MAX_BACKOFF_SECONDS))
                raise
            with self._session() as s:
                by_id = {str(e.id): e for e in s.scalars(select(OutboxEntry).where(OutboxEntry.id.in_(ids)))}
                for res in response["results"]:
                    e = by_id.get(res["change_id"])
                    if e is None:
                        continue
                    status = res["status"]
                    if status in ("applied", "merged"):
                        report.pushed += 1
                        report.merged += status == "merged"
                        newer = s.scalars(
                            select(OutboxEntry).where(
                                OutboxEntry.record_id == e.record_id,
                                OutboxEntry.id != e.id,
                                OutboxEntry.status == "pending",
                            )
                        ).first()
                        if res.get("record"):
                            if newer is None:
                                apply_remote(s, e.entity, res["record"])
                            else:
                                newer.base_version = res["version"]
                                self._set_version(s, e.entity, e.record_id, res["version"])
                        s.delete(e)
                    elif status == "conflict":
                        report.conflicts += 1
                        e.status = "conflict"
                        e.conflict_id = uuid.UUID(res["conflict_id"])
                        e.last_error = f"conflict: {res.get('reason')} {res.get('fields')}"
                    else:
                        report.rejected += 1
                        e.status = "rejected"
                        e.last_error = (res.get("error") or {}).get("message", "rejected")

    @staticmethod
    def _set_version(s: Session, entity: str, record_id, version: int) -> None:
        obj = s.get(ENTITIES[entity].model, record_id)
        if obj is not None:
            obj.version = version

    def _pull(self, report: SyncReport) -> None:
        while True:
            with self._session() as s:
                st = self._state(s)
                page = self.transport.get("/api/v1/sync/pull", {"since": st.pull_cursor})
                local_pending = {(e.entity, str(e.record_id)) for e in s.scalars(select(OutboxEntry))}
                for ch in page["changes"]:
                    if (ch["entity"], ch["id"]) in local_pending:
                        report.skipped_local_pending += 1
                        continue
                    if ch.get("op") == "revoke":  # no longer readable by this user (e.g. made private)
                        obj = s.get(ENTITIES[ch["entity"]].model, uuid.UUID(ch["id"]))
                        if obj is not None:
                            s.delete(obj)
                        report.pulled += 1
                        continue
                    apply_remote(s, ch["entity"], ch["data"])
                    report.pulled += 1
                st.pull_cursor = page["cursor"]
            if not page.get("has_more"):
                return


def _aware(d: dt.datetime) -> dt.datetime:
    return d if d.tzinfo else d.replace(tzinfo=dt.UTC)
