"""Database setup and tenant isolation.

Isolation is enforced inside SQLAlchemy, not in route handlers:

* Every ORM ``SELECT``/``UPDATE``/``DELETE`` touching a :class:`TenantScoped`
  model automatically gets ``tenant_id = :current`` (and for
  :class:`WorkspaceScoped` models ``workspace_id = :current``) appended via
  ``with_loader_criteria``.
* A query on a scoped model in a session with no tenant bound raises
  :class:`TenantScopeError` instead of returning everybody's data.
* Before flush, every new or modified scoped object must belong to the
  session's tenant/workspace.

Only code that explicitly opens a session with ``bypass_tenant=True``
(authentication, platform administration, migrations) can see across tenants.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import JSON, DateTime, MetaData, Uuid, create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    ORMExecuteState,
    Session,
    declared_attr,
    mapped_column,
    sessionmaker,
    with_loader_criteria,
)
from sqlalchemy.sql.util import find_tables

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

JSONType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)
    type_annotation_map = {dict: JSONType, list: JSONType, dt.datetime: DateTime(timezone=True), uuid.UUID: Uuid}


class TenantScopeError(PermissionError):
    pass


class TenantScoped:
    """Mixin: row belongs to one tenant."""

    @declared_attr
    def tenant_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(Uuid, index=True, nullable=False)


class WorkspaceScoped(TenantScoped):
    """Mixin: row belongs to one workspace inside a tenant (the data boundary)."""

    @declared_attr
    def workspace_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(Uuid, index=True, nullable=False)


# ------------------------------------------------------------------ hooks ----
def _scoped_tables() -> tuple[set, set]:
    tenant, workspace = set(), set()
    for mapper in Base.registry.mappers:
        cls = mapper.class_
        if issubclass(cls, TenantScoped):
            tenant.add(mapper.local_table)
        if issubclass(cls, WorkspaceScoped):
            workspace.add(mapper.local_table)
    return tenant, workspace


@event.listens_for(Session, "do_orm_execute")
def _apply_tenant_criteria(state: ORMExecuteState) -> None:
    if not (state.is_select or state.is_update or state.is_delete):
        return
    info = state.session.info
    if info.get("bypass_tenant"):
        return
    # Inspect every table the statement touches, including subqueries
    # (e.g. SELECT count(*) FROM (SELECT ... FROM employees)).
    touched = set(find_tables(state.statement, include_crud=True, include_joins=True, include_aliases=True))
    tenant_tables, workspace_tables = _scoped_tables()
    if not touched & tenant_tables:
        return
    tenant_id = info.get("tenant_id")
    if tenant_id is None:
        raise TenantScopeError("Query on tenant data without a tenant scope")
    workspace_id = info.get("workspace_id")
    if workspace_id is None and touched & workspace_tables:
        raise TenantScopeError("Query on workspace data without a workspace scope")
    # with_loader_criteria applies to every occurrence of the entity,
    # including inside subqueries, joins and relationship loads.
    stmt = state.statement.options(
        with_loader_criteria(TenantScoped, lambda cls: cls.tenant_id == tenant_id, include_aliases=True)
    )
    if workspace_id is not None:
        stmt = stmt.options(
            with_loader_criteria(WorkspaceScoped, lambda cls: cls.workspace_id == workspace_id, include_aliases=True)
        )
    state.statement = stmt


@event.listens_for(Session, "before_flush")
def _check_tenant_on_write(session: Session, flush_context, instances) -> None:
    info = session.info
    if info.get("bypass_tenant"):
        return
    tenant_id = info.get("tenant_id")
    workspace_id = info.get("workspace_id")
    for obj in list(session.new) + list(session.dirty) + list(session.deleted):
        if not isinstance(obj, TenantScoped):
            continue
        if tenant_id is None:
            raise TenantScopeError("Write to tenant data without a tenant scope")
        if obj.tenant_id is None:
            obj.tenant_id = tenant_id
        if obj.tenant_id != tenant_id:
            raise TenantScopeError("Object belongs to another tenant")
        if isinstance(obj, WorkspaceScoped):
            if obj.workspace_id is None:
                obj.workspace_id = workspace_id
            if workspace_id is None or obj.workspace_id != workspace_id:
                raise TenantScopeError("Object belongs to another workspace")


# --------------------------------------------------------------- engine ------
def make_engine(url: str) -> Engine:
    kwargs: dict = {"future": True, "pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _):  # pragma: no cover - trivial
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=5000")
            cur.close()

    return engine


def make_sessionmaker(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=True)


@contextmanager
def scoped_session(
    factory: sessionmaker[Session], *, tenant_id=None, workspace_id=None, bypass_tenant: bool = False
) -> Iterator[Session]:
    session = factory()
    session.info.update(tenant_id=tenant_id, workspace_id=workspace_id, bypass_tenant=bypass_tenant)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
