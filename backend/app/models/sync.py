"""Synchronisation bookkeeping and audit tables."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import BigInteger, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, TenantScoped, WorkspaceScoped, utcnow

BigIntPK = BigInteger().with_variant(Integer, "sqlite")  # SQLite autoincrement needs INTEGER


class ChangeLog(WorkspaceScoped, Base):
    """Append-only feed of server changes; ``seq`` is the pull cursor."""

    __tablename__ = "change_log"
    seq: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    entity: Mapped[str] = mapped_column(String(40))
    record_id: Mapped[uuid.UUID] = mapped_column(index=True)
    version: Mapped[int] = mapped_column(Integer)
    op: Mapped[str] = mapped_column(String(10))  # upsert | delete
    device_id: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class RecordRevision(WorkspaceScoped, Base):
    """Complete revision history. Sensitive values are stored encrypted."""

    __tablename__ = "record_revisions"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    entity: Mapped[str] = mapped_column(String(40))
    record_id: Mapped[uuid.UUID] = mapped_column(index=True)
    version: Mapped[int] = mapped_column(Integer)
    op: Mapped[str] = mapped_column(String(10))
    data: Mapped[dict] = mapped_column(default=dict)
    changed_fields: Mapped[list] = mapped_column(default=list)
    actor_id: Mapped[uuid.UUID | None]
    device_id: Mapped[str | None] = mapped_column(String(100))
    source: Mapped[str] = mapped_column(String(20), default="api")  # api | sync | conflict_resolution
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class SyncReceipt(WorkspaceScoped, Base):
    """Idempotency: a retried push of the same change returns the original result."""

    __tablename__ = "sync_receipts"
    __table_args__ = (UniqueConstraint("workspace_id", "change_id", name="uq_sync_receipt"),)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    change_id: Mapped[uuid.UUID]
    result: Mapped[dict] = mapped_column(default=dict)
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)


class SyncConflict(WorkspaceScoped, Base):
    __tablename__ = "sync_conflicts"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    change_id: Mapped[uuid.UUID]
    entity: Mapped[str] = mapped_column(String(40))
    record_id: Mapped[uuid.UUID] = mapped_column(index=True)
    base_version: Mapped[int] = mapped_column(Integer)
    server_version: Mapped[int] = mapped_column(Integer)
    op: Mapped[str] = mapped_column(String(10))
    client_data: Mapped[dict] = mapped_column(default=dict)  # protected (sensitive encrypted)
    server_data: Mapped[dict] = mapped_column(default=dict)
    fields: Mapped[list] = mapped_column(default=list)  # conflicting field names
    reason: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="open")
    submitted_by: Mapped[uuid.UUID | None]
    device_id: Mapped[str | None] = mapped_column(String(100))
    resolved_by: Mapped[uuid.UUID | None]
    resolution: Mapped[dict | None]
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    resolved_at: Mapped[dt.datetime | None]


class AuditEvent(TenantScoped, Base):
    __tablename__ = "audit_events"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    actor_id: Mapped[uuid.UUID | None]
    action: Mapped[str] = mapped_column(String(60))
    entity: Mapped[str | None] = mapped_column(String(40))
    record_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    details: Mapped[dict] = mapped_column(default=dict)  # never contains clear-text sensitive values
    ip_address: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow, index=True)


# ----------------------------------------------------------- local node -----
class OutboxEntry(WorkspaceScoped, Base):
    """Local (offline) node: changes waiting to be confirmed by the server."""

    __tablename__ = "sync_outbox"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)  # = change_id
    entity: Mapped[str] = mapped_column(String(40))
    record_id: Mapped[uuid.UUID] = mapped_column(index=True)
    op: Mapped[str] = mapped_column(String(10))
    base_version: Mapped[int] = mapped_column(Integer)  # 0 = created offline
    fields: Mapped[dict] = mapped_column(default=dict)
    changed_fields: Mapped[list] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | conflict
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    conflict_id: Mapped[uuid.UUID | None]
    created_at: Mapped[dt.datetime] = mapped_column(default=utcnow)
    next_attempt_at: Mapped[dt.datetime | None]


class SyncState(WorkspaceScoped, Base):
    """Local node: pull cursor and last confirmed sync."""

    __tablename__ = "sync_state"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    pull_cursor: Mapped[int] = mapped_column(BigIntPK, default=0)
    last_success_at: Mapped[dt.datetime | None]
    last_attempt_at: Mapped[dt.datetime | None]
    last_error: Mapped[str | None] = mapped_column(Text)
    history: Mapped[list] = mapped_column(default=list)  # last N sync runs (audit)
