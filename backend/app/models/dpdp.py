"""Data-principal requests under the Digital Personal Data Protection Act, 2023 (India):
access, correction and erasure requests about an employee or a student."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import Date, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.domain import Syncable


class DataRequest(Syncable, Base):
    """received → in_progress → completed | refused (with a reason). Status, dates and the
    erasure approval change only through /dpdp endpoints (internal permission)."""

    __tablename__ = "data_requests"
    subject_entity: Mapped[str] = mapped_column(String(20), index=True)  # employee | student
    subject_id: Mapped[uuid.UUID] = mapped_column(index=True)
    request_type: Mapped[str] = mapped_column(String(20))  # access | correction | erasure
    requester_name: Mapped[str | None] = mapped_column(String(200))
    requester_relation: Mapped[str | None] = mapped_column(String(50))  # self, parent, guardian, nominee
    received_via: Mapped[str | None] = mapped_column(String(50))  # letter, email, in person
    received_on: Mapped[dt.date] = mapped_column(Date)
    sla_due_on: Mapped[dt.date | None] = mapped_column(Date)
    details: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="received")
    rules_version: Mapped[str | None] = mapped_column(String(60))
    handled_by: Mapped[uuid.UUID | None]
    started_at: Mapped[dt.datetime | None]
    completed_at: Mapped[dt.datetime | None]
    resolution_note: Mapped[str | None] = mapped_column(Text)
    refusal_reason: Mapped[str | None] = mapped_column(Text)
    # erasure: proposed plan (field names and retained records, never values) and approval
    erasure_plan: Mapped[dict | None]
    erasure_proposed_by: Mapped[uuid.UUID | None]
    erasure_proposed_at: Mapped[dt.datetime | None]
    erasure_approved_by: Mapped[uuid.UUID | None]
    erasure_approved_at: Mapped[dt.datetime | None]
    outcome: Mapped[dict | None]
