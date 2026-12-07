"""Workflow engine: definitions (data, approved before use), instances, tasks, notifications."""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import Date, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.domain import Syncable


class WorkflowDefinition(Syncable, Base):
    """Ordered approval steps for one entity type. Approved definitions are frozen;
    a change is a new version (same key, def_version + 1)."""

    __tablename__ = "workflow_definitions"
    key: Mapped[str] = mapped_column(String(63), index=True)
    def_version: Mapped[int] = mapped_column(Integer, default=1)
    entity: Mapped[str] = mapped_column(String(40), index=True)  # leave_application, form_submission, ...
    name_en: Mapped[str] = mapped_column(String(300))
    name_gu: Mapped[str | None] = mapped_column(String(300))
    definition: Mapped[dict] = mapped_column(default=dict)  # {"steps": [...]} see app/workflow/definition.py
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft, approved, retired
    approved_by: Mapped[uuid.UUID | None]
    approved_at: Mapped[dt.datetime | None]
    approval_note: Mapped[str | None] = mapped_column(Text)


class WorkflowInstance(Syncable, Base):
    """One run of a definition for one record."""

    __tablename__ = "workflow_instances"
    definition_id: Mapped[uuid.UUID] = mapped_column(index=True)
    definition_key: Mapped[str] = mapped_column(String(63))
    entity: Mapped[str] = mapped_column(String(40), index=True)
    record_id: Mapped[uuid.UUID] = mapped_column(index=True)
    school_id: Mapped[uuid.UUID | None]
    title_en: Mapped[str] = mapped_column(String(300))
    title_gu: Mapped[str | None] = mapped_column(String(300))
    # in_progress, returned (to the submitter), approved, rejected, cancelled
    status: Mapped[str] = mapped_column(String(20), default="in_progress", index=True)
    current_step: Mapped[int | None]
    submitted_by: Mapped[uuid.UUID | None]
    submitted_at: Mapped[dt.datetime | None]
    decided_by: Mapped[uuid.UUID | None]
    decided_at: Mapped[dt.datetime | None]
    # record fields the step conditions were evaluated against (at submission)
    facts: Mapped[dict] = mapped_column(default=dict)
    history: Mapped[list] = mapped_column(default=list)  # [{at, by, step, action, comment}]


class WorkflowTask(Syncable, Base):
    """One step of an instance waiting for (or done by) a person in a role."""

    __tablename__ = "workflow_tasks"
    instance_id: Mapped[uuid.UUID] = mapped_column(index=True)
    step_index: Mapped[int] = mapped_column(Integer)
    step_key: Mapped[str] = mapped_column(String(63))
    name_en: Mapped[str] = mapped_column(String(300))
    name_gu: Mapped[str | None] = mapped_column(String(300))
    assigned_role: Mapped[str] = mapped_column(String(50), index=True)
    assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    school_id: Mapped[uuid.UUID | None]
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)  # open, done, returned, cancelled
    action: Mapped[str | None] = mapped_column(String(20))  # approve, reject, return
    acted_by: Mapped[uuid.UUID | None]
    acted_at: Mapped[dt.datetime | None]
    comment: Mapped[str | None] = mapped_column(Text)
    due_date: Mapped[dt.date | None] = mapped_column(Date)


class Notification(Syncable, Base):
    """In-app notification for one user (task assigned, record decided)."""

    __tablename__ = "notifications"
    user_id: Mapped[uuid.UUID] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(String(30))  # task_assigned, decided, returned
    title_en: Mapped[str] = mapped_column(String(300))
    title_gu: Mapped[str | None] = mapped_column(String(300))
    link: Mapped[str | None] = mapped_column(String(500))
    entity: Mapped[str | None] = mapped_column(String(40))
    record_id: Mapped[uuid.UUID | None]
    read_at: Mapped[dt.datetime | None]
