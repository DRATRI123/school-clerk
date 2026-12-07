"""Saved report definitions (Part 16). The definition is a declarative,
validated query (see :mod:`app.reports.query`), never SQL."""

from __future__ import annotations

import uuid

from sqlalchemy import Boolean, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.models.domain import Syncable


class ReportDefinition(Syncable, Base):
    __tablename__ = "report_definitions"
    name_en: Mapped[str] = mapped_column(String(200))
    name_gu: Mapped[str | None] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    entity: Mapped[str] = mapped_column(String(40))
    definition: Mapped[dict] = mapped_column(default=dict)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    # shared: visible to (and runnable by) everyone in the workspace with report.read
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
