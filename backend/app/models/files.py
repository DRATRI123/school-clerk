"""Document management: stored files (content-addressed), documents with versions,
and retention policies (data, approved before use)."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import BigInteger, Date, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.domain import Syncable


class StoredFile(Syncable, Base):
    """One blob of bytes, identified by its SHA-256. Deduplicated per workspace (row)
    and per tenant (bytes: the storage key is derived from the tenant and the hash)."""

    __tablename__ = "stored_files"
    __table_args__ = (UniqueConstraint("workspace_id", "sha256", name="uq_stored_file_sha256"),)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    mime_type: Mapped[str] = mapped_column(String(120))
    original_name: Mapped[str] = mapped_column(String(255))
    storage_key: Mapped[str] = mapped_column(String(400))
    storage_driver: Mapped[str] = mapped_column(String(20), default="local")


class DocumentRecord(Syncable, Base):
    """A titled document in the library, optionally linked to a record
    (employee, service_event, pension_case, leave_application, school)."""

    __tablename__ = "document_records"
    title: Mapped[str] = mapped_column(String(300))
    category: Mapped[str] = mapped_column(String(63), index=True)
    description: Mapped[str | None] = mapped_column(Text)
    linked_entity: Mapped[str | None] = mapped_column(String(40), index=True)
    linked_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    tags: Mapped[list] = mapped_column(default=list)
    document_date: Mapped[dt.date | None] = mapped_column(Date)
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    current_file_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("stored_files.id"))
    deletion_reason: Mapped[str | None] = mapped_column(Text)


class DocumentVersion(Syncable, Base):
    """Every upload of a document. Old versions are kept and stay downloadable."""

    __tablename__ = "document_versions"
    __table_args__ = (UniqueConstraint("document_id", "version_no", name="uq_document_version_no"),)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document_records.id"), index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stored_files.id"))
    original_name: Mapped[str] = mapped_column(String(255))
    note: Mapped[str | None] = mapped_column(Text)
    uploaded_by: Mapped[uuid.UUID | None]


class RetentionPolicy(Syncable, Base):
    """Category → keep N years (None = forever). Used by the report only once approved."""

    __tablename__ = "retention_policies"
    category: Mapped[str] = mapped_column(String(63), index=True)
    label_en: Mapped[str] = mapped_column(String(300))
    label_gu: Mapped[str | None] = mapped_column(String(300))
    keep_years: Mapped[int | None]  # None = keep forever
    reference: Mapped[str | None] = mapped_column(String(300))  # GR / rule reference
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft, approved, retired
    approved_by: Mapped[uuid.UUID | None]
    approved_at: Mapped[dt.datetime | None]
    approval_note: Mapped[str | None] = mapped_column(Text)
