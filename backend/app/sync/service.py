"""The single write path for synchronised data.

API edits, offline-device pushes and conflict resolutions all go through
:class:`RecordService`, so validation, permissions, revision history, the
change feed, audit logging and plan limits behave identically everywhere.

Cloud mode: every write bumps ``version``, appends a revision and a
``change_log`` row (the pull feed).
Local mode (desktop/offline node): writes keep the last *server-confirmed*
version and enqueue an :class:`OutboxEntry`; the sync client pushes it and
only marks it done when the server confirms.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import utcnow
from app.models import (
    AuditEvent,
    ChangeLog,
    Employee,
    OutboxEntry,
    Plan,
    RecordRevision,
    Subscription,
    SyncConflict,
    SyncReceipt,
)
from app.school_admin.numbering import NumberingError

from .registry import (
    ENTITIES,
    ENTITY_PERMISSIONS,
    MODEL_SPECS,
    EntitySpec,
    from_json,
    protect,
    reveal,
    serialize,
    to_json,
)


class ServiceError(Exception):
    status = 400
    code = "bad_request"

    def __init__(self, message: str, *, code: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}
        if code:
            self.code = code


class NotFound(ServiceError):
    status = 404
    code = "not_found"


class Forbidden(ServiceError):
    status = 403
    code = "forbidden"


class VersionConflict(ServiceError):
    status = 409
    code = "version_conflict"


class LimitExceeded(ServiceError):
    status = 402
    code = "plan_limit"


@dataclass
class Actor:
    user_id: uuid.UUID | None
    permissions: frozenset[str]
    school_ids: list[str] | None = None  # None = all schools
    device_id: str | None = None
    ip: str | None = None
    role: str | None = None  # membership role (owner/admin may change others' shared rows)

    def can(self, perm: str) -> bool:
        return perm in self.permissions

    def require(self, perm: str) -> None:
        if perm not in self.permissions:
            raise Forbidden(f"Permission required: {perm}")


@dataclass
class PushChange:
    change_id: uuid.UUID
    entity: str
    record_id: uuid.UUID
    op: str  # upsert | delete
    base_version: int
    fields: dict = field(default_factory=dict)
    changed_fields: list[str] | None = None


# Extra checks on writes, registered by other modules (e.g. the workflow gate, which
# keeps approval fields from being set by a plain edit or a sync push while an approved
# workflow applies). Each is called as ``check(service, spec, obj_or_None, values)``
# with the cleaned values about to be written and may raise a ServiceError.
WRITE_CHECKS: list = []


def spec_for(entity: str) -> EntitySpec:
    spec = ENTITIES.get(entity)
    if spec is None:
        raise ServiceError(f"Unknown entity '{entity}'", code="unknown_entity")
    return spec


# Attempts to find a free server-assigned number when concurrent writers race for it.
NUMBERING_ATTEMPTS = 5


class RecordService:
    def __init__(self, session: Session, actor: Actor, mode: str = "cloud"):
        self.s = session
        self.actor = actor
        self.mode = mode

    # ------------------------------------------------------------ reads ----
    def get(self, entity: str, record_id, *, include_deleted: bool = False):
        spec = spec_for(entity)
        self.actor.require(ENTITY_PERMISSIONS[entity][0])
        obj = self.s.get(spec.model, _uuid(record_id))
        if obj is None or (obj.deleted_at is not None and not include_deleted) or not self.can_see(obj):
            raise NotFound(f"{entity} not found")
        return obj

    def query(self, entity: str):
        """Live rows of ``entity`` this actor may read: every list, report and search
        builds on this, so school scope and row-level visibility apply everywhere."""
        spec = spec_for(entity)
        self.actor.require(ENTITY_PERMISSIONS[entity][0])
        stmt = select(spec.model).where(spec.model.deleted_at.is_(None))
        for cond in self.row_filter(entity, spec.model):
            stmt = stmt.where(cond)
        return stmt

    def row_filter(self, entity: str, model) -> list:
        """SQL conditions restricting ``model`` (the class or an alias) to rows the actor
        may see; also used for joined relations in reports."""
        spec = spec_for(entity)
        conds = []
        ids = self.actor.school_ids
        if ids is not None:
            uids = [_uuid(x) for x in ids]
            if spec.school_scoped:
                cond = model.school_id.in_(uids)
                conds.append(or_(cond, model.school_id.is_(None)) if spec.school_optional else cond)
            if spec.employee_scoped:
                in_scope = select(Employee.id).where(or_(Employee.school_id.in_(uids), Employee.school_id.is_(None)))
                conds.append(or_(model.employee_id.is_(None), model.employee_id.in_(in_scope)))
        if spec.visibility is not None:
            conds.append(spec.visibility.clause(self.actor, model))
        return conds

    def can_see(self, obj) -> bool:
        """Python counterpart of :meth:`row_filter` for a loaded row (deleted or not)."""
        spec = MODEL_SPECS.get(type(obj))
        if not self._school_ok(obj):
            return False
        return spec is None or spec.visibility is None or spec.visibility.allows(self.actor, obj)

    def to_dict(self, entity: str, obj) -> dict:
        spec = spec_for(entity)
        data = serialize(spec, obj)
        return reveal(spec, protect(spec, data), include_sensitive=self.actor.can(spec.sensitive_read))

    # ----------------------------------------------------------- writes ----
    def create(self, entity: str, fields: dict, record_id=None):
        spec = spec_for(entity)
        self.actor.require(ENTITY_PERMISSIONS[entity][1])
        clean = self._clean(spec, fields, creating=True)
        rid = _uuid(record_id) if record_id else uuid.uuid4()
        if self.s.get(spec.model, rid) is not None:
            raise VersionConflict(f"{entity} {rid} already exists")
        self._check_limits(spec)
        vis = spec.visibility
        if vis is not None and vis.assign_owner:
            owner = clean.get(vis.owner_field)
            if owner is not None and str(owner) != str(self.actor.user_id) and not vis.bypass(self.actor):
                raise Forbidden(f"'{vis.owner_field}' must be the current user")
            clean[vis.owner_field] = self.actor.user_id
        self._run_checks(spec, None, clean)
        if spec.assign_numbers is None or self.mode != "cloud":
            obj = self._insert(spec, rid, clean)
        else:
            obj = self._insert_numbered(spec, rid, clean)
        self._after_write(spec, obj, "upsert", sorted(clean), source="api", base_version=0, fields=clean)
        return obj

    def _insert(self, spec: EntitySpec, rid: uuid.UUID, clean: dict):
        self._check_unique(spec, clean, None)
        obj = spec.model(id=rid, **clean)
        obj.version = 1 if self.mode == "cloud" else 0
        obj.updated_by = self.actor.user_id
        obj.created_at = obj.updated_at = utcnow()
        if not self._school_ok(obj):
            raise Forbidden("Not permitted for this school")
        self.s.add(obj)
        self.s.flush()
        return obj

    def _insert_numbered(self, spec: EntitySpec, rid: uuid.UUID, clean: dict):
        """The server owns register numbers: whatever number the client sent is provisional.
        If a concurrent writer took the number between reading the maximum and inserting,
        the unique check / constraint fails inside a savepoint and the next number is tried."""
        for attempt in range(NUMBERING_ATTEMPTS):
            try:
                spec.assign_numbers(self, clean)
            except NumberingError as exc:
                raise ServiceError(str(exc), code="invalid_value") from exc
            savepoint = self.s.begin_nested()
            try:
                obj = self._insert(spec, rid, clean)
            except (IntegrityError, VersionConflict) as exc:
                savepoint.rollback()
                if isinstance(exc, VersionConflict) and exc.code != "duplicate":
                    raise
                if attempt == NUMBERING_ATTEMPTS - 1:
                    raise VersionConflict(
                        "Could not assign a register number; please try again", code="numbering_busy"
                    ) from exc
                continue
            savepoint.commit()
            return obj
        raise AssertionError("unreachable")

    def update(
        self, entity: str, record_id, fields: dict, *, expected_version: int | None = None, unlock: bool = False
    ):
        spec = spec_for(entity)
        self.actor.require(ENTITY_PERMISSIONS[entity][1])
        obj = self.get(entity, record_id)
        self._check_owner_write(spec, obj)
        if not unlock:
            self._check_unlocked(spec, obj)
        if expected_version is not None and obj.version != expected_version:
            raise VersionConflict(
                "Record was changed by someone else; reload and try again", details={"current_version": obj.version}
            )
        clean = self._clean(spec, fields)
        changed = self._changed(spec, obj, clean)
        if not changed:
            return obj
        self._check_immutable(spec, changed)
        base = obj.version
        self._run_checks(spec, obj, {k: clean[k] for k in changed})
        self._check_unique(spec, {k: clean[k] for k in changed}, obj)
        self._apply(obj, {k: clean[k] for k in changed})
        if not self._school_ok(obj):
            raise Forbidden("Not permitted for this school")
        self._bump(obj)
        self._after_write(
            spec, obj, "upsert", changed, source="api", base_version=base, fields={k: clean[k] for k in changed}
        )
        return obj

    def delete(self, entity: str, record_id, *, expected_version: int | None = None):
        spec = spec_for(entity)
        self.actor.require(ENTITY_PERMISSIONS[entity][1])
        if entity == "employee":
            self.actor.require("employee.delete")
        if spec.delete_permission:
            self.actor.require(spec.delete_permission)
        obj = self.get(entity, record_id)
        self._check_owner_write(spec, obj)
        self._check_unlocked(spec, obj)
        if expected_version is not None and obj.version != expected_version:
            raise VersionConflict("Record was changed by someone else", details={"current_version": obj.version})
        base = obj.version
        obj.deleted_at = utcnow()
        self._bump(obj)
        self._after_write(spec, obj, "delete", ["deleted_at"], source="api", base_version=base, fields={})
        return obj

    def import_records(self, spec: EntitySpec, rows: list[dict]) -> list:
        """Restore of a workspace export (``app/dataport``): insert rows exactly as exported
        (version, dates, statuses, approvals, register numbers) into an empty workspace.
        The caller has verified the export and that the actor is the owner. Each row gets
        a revision (source ``restore``) and a change-log entry, so devices pull it."""
        self.actor.require("data.export")
        objs = []
        for r in rows:
            obj = spec.model(id=r["id"], **r["fields"])
            obj.version = r["version"]
            obj.created_at = r["created_at"] or utcnow()
            obj.updated_at = r["updated_at"] or obj.created_at
            obj.updated_by = r["updated_by"]
            obj.deleted_at = r["deleted_at"]
            self.s.add(obj)
            objs.append(obj)
        self.s.flush()
        for obj, r in zip(objs, rows, strict=True):
            op = "delete" if obj.deleted_at is not None else "upsert"
            self.s.add(
                RecordRevision(
                    entity=spec.name,
                    record_id=obj.id,
                    version=obj.version,
                    op=op,
                    data=protect(spec, serialize(spec, obj)),
                    changed_fields=sorted(r["fields"]),
                    actor_id=self.actor.user_id,
                    device_id=self.actor.device_id,
                    source="restore",
                )
            )
            if self.mode == "cloud":
                self.s.add(ChangeLog(entity=spec.name, record_id=obj.id, version=obj.version, op=op, device_id=None))
        self.s.flush()
        return objs

    # ---------------------------------------------------------- helpers ----
    @staticmethod
    def _check_unlocked(spec: EntitySpec, obj) -> None:
        if spec.is_locked(obj):
            field = spec.locked_when[0]
            raise Forbidden(
                f"This {spec.name.replace('_', ' ')} is {getattr(obj, field)} and can no longer be edited",
                code="locked",
            )

    def _check_owner_write(self, spec: EntitySpec, obj) -> None:
        if spec.visibility is not None and not spec.visibility.may_write(self.actor, obj):
            raise Forbidden(f"Only the person who created this {spec.name.replace('_', ' ')} can change it")

    @staticmethod
    def _check_immutable(spec: EntitySpec, changed) -> None:
        frozen = sorted(set(changed) & spec.immutable)
        if frozen:
            raise Forbidden(f"These fields cannot be changed once created: {', '.join(frozen)}", code="immutable")

    def _clean(self, spec: EntitySpec, fields: dict, creating: bool = False) -> dict:
        allowed = set(spec.fields)
        unknown = set(fields) - allowed
        if unknown:
            raise ServiceError(f"Unknown fields: {', '.join(sorted(unknown))}", code="unknown_fields")
        for f in fields:
            perm = (spec.guarded or {}).get(f)
            if perm and not self.actor.can(perm) and (fields[f] is not None or not creating):
                raise Forbidden(f"Permission required to change '{f}': {perm}")
        try:
            return {k: from_json(spec, k, v) for k, v in fields.items()}
        except (ValueError, TypeError, ArithmeticError) as exc:
            raise ServiceError(f"Invalid value: {exc}", code="invalid_value") from exc

    def _run_checks(self, spec: EntitySpec, obj, values: dict) -> None:
        for check in WRITE_CHECKS:
            check(self, spec, obj, values)

    @staticmethod
    def _changed(spec: EntitySpec, obj, clean: dict) -> list[str]:
        return sorted(k for k, v in clean.items() if to_json(getattr(obj, k)) != to_json(v))

    @staticmethod
    def _apply(obj, values: dict) -> None:
        for k, v in values.items():
            setattr(obj, k, v)

    def _bump(self, obj) -> None:
        obj.updated_at = utcnow()
        obj.updated_by = self.actor.user_id
        if self.mode == "cloud":
            obj.version += 1

    def _check_unique(self, spec: EntitySpec, values: dict, obj) -> None:
        """Clear 409 instead of a database integrity error (GR numbers, serial numbers)."""
        for group in spec.unique:
            if not set(group) & set(values):
                continue
            current = {f: values[f] if f in values else getattr(obj, f, None) for f in group}
            if any(v is None for v in current.values()):
                continue
            stmt = select(spec.model.id).where(*(getattr(spec.model, f) == v for f, v in current.items()))
            if obj is not None:
                stmt = stmt.where(spec.model.id != obj.id)
            with self.s.no_autoflush:
                taken = self.s.scalars(stmt.limit(1)).first()
            if taken is not None:
                shown = ", ".join(f"{f}={to_json(v)}" for f, v in current.items() if f != "school_id")
                raise VersionConflict(
                    f"Another {spec.name.replace('_', ' ')} already has {shown}",
                    code="duplicate",
                    details={"fields": list(group), "existing_id": str(taken)},
                )

    def _school_ok(self, obj) -> bool:
        spec = MODEL_SPECS.get(type(obj))
        if self.actor.school_ids is None or spec is None:
            return True
        allowed = {str(x) for x in self.actor.school_ids}
        if spec.school_scoped and obj.school_id is not None and str(obj.school_id) not in allowed:
            return False
        if spec.employee_scoped and getattr(obj, "employee_id", None) is not None:
            with self.s.no_autoflush:
                emp = self.s.get(Employee, obj.employee_id)
            if emp is not None and emp.school_id is not None and str(emp.school_id) not in allowed:
                return False
        return True

    def _check_limits(self, spec: EntitySpec) -> None:
        if self.mode != "cloud" or spec.model is not Employee:
            return
        sub = self.s.scalars(select(Subscription).order_by(Subscription.created_at.desc())).first()
        if sub is None:
            return
        if sub.status.value in ("suspended", "cancelled"):
            raise LimitExceeded("Subscription is not active")
        plan = self.s.scalars(select(Plan).where(Plan.key == sub.plan_key)).first()
        limit = (plan.limits or {}).get("employees", -1) if plan else -1
        if limit is not None and limit >= 0:
            count = self.s.scalar(select(func.count()).select_from(Employee).where(Employee.deleted_at.is_(None)))
            if count >= limit:
                raise LimitExceeded(f"Your plan allows {limit} employees. Upgrade to add more.")

    def _after_write(
        self, spec: EntitySpec, obj, op: str, changed: list[str], *, source: str, base_version: int, fields: dict
    ) -> None:
        self.s.flush()
        snapshot = protect(spec, serialize(spec, obj))
        self.s.add(
            RecordRevision(
                entity=spec.name,
                record_id=obj.id,
                version=obj.version,
                op=op,
                data=snapshot,
                changed_fields=changed,
                actor_id=self.actor.user_id,
                device_id=self.actor.device_id,
                source=source,
            )
        )
        if self.mode == "cloud":
            self.s.add(
                ChangeLog(
                    entity=spec.name, record_id=obj.id, version=obj.version, op=op, device_id=self.actor.device_id
                )
            )
        elif source == "api":
            self._enqueue(spec, obj, op, changed, base_version, fields)
        self.audit(
            f"{spec.name}.{'delete' if op == 'delete' else 'write'}",
            spec.name,
            obj.id,
            {"fields": changed, "version": obj.version, "source": source},
        )

    def _enqueue(self, spec: EntitySpec, obj, op: str, changed: list[str], base_version: int, fields: dict) -> None:
        """Local mode: coalesce with any pending change for the same record."""
        json_fields = protect(spec, {k: to_json(v) for k, v in fields.items()})
        pending = self.s.scalars(
            select(OutboxEntry).where(
                OutboxEntry.entity == spec.name, OutboxEntry.record_id == obj.id, OutboxEntry.status == "pending"
            )
        ).first()
        if pending is not None:
            pending.fields = {**pending.fields, **json_fields}
            pending.changed_fields = sorted(set(pending.changed_fields) | set(changed))
            pending.op = op
            return
        self.s.add(
            OutboxEntry(
                id=uuid.uuid4(),
                entity=spec.name,
                record_id=obj.id,
                op=op,
                base_version=obj.version,
                fields=json_fields,
                changed_fields=changed,
            )
        )

    def audit(self, action: str, entity: str | None = None, record_id=None, details: dict | None = None) -> None:
        self.s.add(
            AuditEvent(
                workspace_id=self.s.info.get("workspace_id"),
                actor_id=self.actor.user_id,
                action=action,
                entity=entity,
                record_id=record_id,
                details=details or {},
                ip_address=self.actor.ip,
            )
        )

    # ============================================================ SYNC =====
    def push(self, changes: list[PushChange], *, masked: bool = False) -> list[dict]:
        self.actor.require("sync.use")
        results = []
        for ch in changes:
            receipt = self.s.scalars(select(SyncReceipt).where(SyncReceipt.change_id == ch.change_id)).first()
            if receipt is not None:
                results.append({**receipt.result, "duplicate": True})
                continue
            nested = self.s.begin_nested()
            try:
                result = self._push_one(ch, masked=masked)
                nested.commit()
            except ServiceError as exc:
                nested.rollback()
                result = {"status": "rejected", "error": {"code": exc.code, "message": exc.message}}
            result.update(change_id=str(ch.change_id), entity=ch.entity, record_id=str(ch.record_id))
            self.s.add(SyncReceipt(change_id=ch.change_id, result=result))
            self.s.flush()
            results.append(result)
        return results

    def _push_one(self, ch: PushChange, *, masked: bool = False) -> dict:
        spec = spec_for(ch.entity)
        self.actor.require(ENTITY_PERMISSIONS[ch.entity][1])
        if ch.op not in ("upsert", "delete"):
            raise ServiceError("op must be upsert or delete")
        if ch.op == "delete" and spec.delete_permission:
            self.actor.require(spec.delete_permission)
        client_fields = dict(ch.fields)  # plaintext over TLS; encrypted again at rest
        client_changed = list(ch.changed_fields if ch.changed_fields is not None else client_fields)
        obj = self.s.get(spec.model, ch.record_id)

        if obj is None:
            if ch.op == "delete":
                return {"status": "applied", "version": 0, "record": None}
            created = self.create(ch.entity, client_fields, record_id=ch.record_id)
            self._mark_sync_source(created)
            return {
                "status": "applied",
                "version": created.version,
                "record": self._sync_view(spec, created, masked=masked),
            }

        if not self.can_see(obj):
            # hidden rows (another user's, another school's) are reported as unknown,
            # never echoed back with their data
            raise NotFound(f"{ch.entity} not found")
        self._check_owner_write(spec, obj)
        if ch.base_version > obj.version:
            raise ServiceError("base_version is ahead of the server", code="invalid_base_version")
        self._check_unlocked(spec, obj)

        clean = self._clean(spec, {k: client_fields[k] for k in client_changed if k in client_fields})
        differing = self._changed(spec, obj, clean)

        conflict_reason = None
        conflict_fields: list[str] = []
        if ch.base_version < obj.version:
            server_changed = self._changed_since(spec, obj.id, ch.base_version)
            if obj.deleted_at is not None and ch.op == "upsert":
                conflict_reason, conflict_fields = "deleted_on_server", differing
            elif ch.op == "delete":
                conflict_reason, conflict_fields = "modified_on_server", sorted(server_changed)
            elif spec.policy == "strict" and server_changed and differing:
                conflict_reason, conflict_fields = "concurrent_edit_strict", differing
            elif set(differing) & spec.strict_fields and server_changed & spec.strict_fields:
                conflict_reason = "concurrent_edit_strict"
                conflict_fields = sorted((set(differing) | server_changed) & spec.strict_fields)
            else:
                overlap = sorted(set(differing) & server_changed)
                if overlap:
                    conflict_reason, conflict_fields = "concurrent_edit", overlap

        if conflict_reason:
            conflict = SyncConflict(
                change_id=ch.change_id,
                entity=ch.entity,
                record_id=obj.id,
                base_version=ch.base_version,
                server_version=obj.version,
                op=ch.op,
                client_data=protect(spec, {k: to_json(v) for k, v in clean.items()}),
                server_data=protect(spec, serialize(spec, obj)),
                fields=conflict_fields,
                reason=conflict_reason,
                submitted_by=self.actor.user_id,
                device_id=self.actor.device_id,
            )
            self.s.add(conflict)
            self.s.flush()
            self.audit("sync.conflict", ch.entity, obj.id, {"fields": conflict_fields, "reason": conflict_reason})
            return {
                "status": "conflict",
                "conflict_id": str(conflict.id),
                "reason": conflict_reason,
                "fields": conflict_fields,
                "version": obj.version,
                "record": self._sync_view(spec, obj, masked=masked),
            }

        status = "applied" if ch.base_version == obj.version else "merged"
        if ch.op == "delete":
            if obj.deleted_at is None:
                obj.deleted_at = utcnow()
                self._bump(obj)
                self._after_write(
                    spec, obj, "delete", ["deleted_at"], source="sync", base_version=ch.base_version, fields={}
                )
        elif differing:
            self._check_immutable(spec, differing)
            base = obj.version
            self._run_checks(spec, obj, {k: clean[k] for k in differing})
            self._check_unique(spec, {k: clean[k] for k in differing}, obj)
            self._apply(obj, {k: clean[k] for k in differing})
            if not self._school_ok(obj):
                raise Forbidden("Not permitted for this school")
            self._bump(obj)
            self._after_write(
                spec,
                obj,
                "upsert",
                differing,
                source="sync",
                base_version=base,
                fields={k: clean[k] for k in differing},
            )
        return {"status": status, "version": obj.version, "record": self._sync_view(spec, obj, masked=masked)}

    def _mark_sync_source(self, obj) -> None:
        rev = self.s.scalars(
            select(RecordRevision).where(RecordRevision.record_id == obj.id).order_by(RecordRevision.created_at.desc())
        ).first()
        if rev is not None:
            rev.source = "sync"

    def _changed_since(self, spec: EntitySpec, record_id, base_version: int) -> set[str]:
        revs = self.s.scalars(
            select(RecordRevision.changed_fields).where(
                RecordRevision.entity == spec.name,
                RecordRevision.record_id == record_id,
                RecordRevision.version > base_version,
            )
        )
        out: set[str] = set()
        for fields in revs:
            out |= set(fields or [])
        return out

    def _sync_view(self, spec: EntitySpec, obj, *, masked: bool = False) -> dict:
        if masked:
            # browser caches: sensitive values only ever leave masked, whatever the permission
            return reveal(spec, protect(spec, serialize(spec, obj)), include_sensitive=False)
        return serialize(spec, obj, include_sensitive=self.actor.can(spec.sensitive_read))

    def pull(self, since: int, limit: int, *, entities: set[str] | None = None, masked: bool = False) -> dict:
        """Changes after ``since``. Rows the actor may not read are skipped, but the
        cursor still moves past them (it is the last change-log row *scanned*), so a
        page made only of hidden rows returns no changes and a client never stalls.
        A row that the device could read before but no longer can (a report made
        private) is sent as ``op: "revoke"`` without data, so the device drops it.

        ``entities`` limits the page to those entity types (the cursor still moves past
        the others, so a client that widens its set must pull again from 0). ``masked``
        sends sensitive fields masked even to users allowed to read them (browser caches)."""
        self.actor.require("sync.use")
        rows = self.s.scalars(
            select(ChangeLog).where(ChangeLog.seq > since).order_by(ChangeLog.seq).limit(limit + 1)
        ).all()
        has_more = len(rows) > limit
        rows = rows[:limit]
        latest: dict[tuple[str, uuid.UUID], ChangeLog] = {}
        for r in rows:
            latest[(r.entity, r.record_id)] = r
        changes = []
        for (entity, rid), r in sorted(latest.items(), key=lambda kv: kv[1].seq):
            spec = ENTITIES.get(entity)
            if spec is None or not self.actor.can(ENTITY_PERMISSIONS[entity][0]):
                continue
            if entities is not None and entity not in entities:
                continue
            obj = self.s.get(spec.model, rid)
            if obj is None:
                continue
            if not self.can_see(obj):
                if self._school_ok(obj) and self._was_visible(spec, rid):
                    changes.append({"seq": r.seq, "entity": entity, "id": str(rid), "op": "revoke", "data": None})
                continue
            changes.append(
                {
                    "seq": r.seq,
                    "entity": entity,
                    "id": str(rid),
                    "version": obj.version,
                    "op": "delete" if obj.deleted_at is not None else "upsert",
                    "data": self._sync_view(spec, obj, masked=masked),
                }
            )
        cursor = rows[-1].seq if rows else since
        return {"changes": changes, "cursor": cursor, "has_more": has_more, "server_time": utcnow().isoformat()}

    def _was_visible(self, spec: EntitySpec, record_id) -> bool:
        """Could this actor read an earlier version of a row it can no longer see?
        Only rows with a share flag can be withdrawn; owners never change."""
        vis = spec.visibility
        if vis is None or vis.shared_flag is None:
            return False
        snapshots = self.s.scalars(
            select(RecordRevision.data).where(RecordRevision.entity == spec.name, RecordRevision.record_id == record_id)
        )
        return any(vis.allows(self.actor, d or {}) for d in snapshots)

    def can_see_conflict(self, c: SyncConflict) -> bool:
        """A conflict shows record data: only for readers of that entity and row."""
        spec = ENTITIES.get(c.entity)
        if spec is None or not self.actor.can(ENTITY_PERMISSIONS[c.entity][0]):
            return False
        obj = self.s.get(spec.model, c.record_id)
        return obj is not None and self.can_see(obj)

    def resolve_conflict(self, conflict_id, strategy: str, fields: dict | None = None) -> dict:
        self.actor.require("sync.resolve")
        c = self.s.get(SyncConflict, _uuid(conflict_id))
        if c is None or not self.can_see_conflict(c):
            raise NotFound("Conflict not found")
        if c.status != "open":
            raise ServiceError("Conflict already resolved", code="already_resolved")
        spec = spec_for(c.entity)
        self.actor.require(ENTITY_PERMISSIONS[c.entity][1])
        obj = self.s.get(spec.model, c.record_id)
        if obj is None:
            raise NotFound("Record no longer exists")
        self._check_owner_write(spec, obj)
        if strategy == "server":
            values: dict = {}
        elif strategy == "client":
            values = reveal(spec, c.client_data, include_sensitive=True)
        elif strategy == "merge":
            values = dict(fields or {})
        else:
            raise ServiceError("strategy must be server, client or merge")

        if c.op == "delete" and strategy == "client":
            if obj.deleted_at is None:
                self.delete(c.entity, obj.id)
        elif values:
            if obj.deleted_at is not None:
                obj.deleted_at = None  # restoring a server-deleted record with client data
                self._bump(obj)
                self._after_write(
                    spec,
                    obj,
                    "upsert",
                    ["deleted_at"],
                    source="conflict_resolution",
                    base_version=obj.version - 1,
                    fields={},
                )
            clean = self._clean(spec, values)
            changed = self._changed(spec, obj, clean)
            if changed:
                self._check_immutable(spec, changed)
                base = obj.version
                self._check_unique(spec, {k: clean[k] for k in changed}, obj)
                self._apply(obj, {k: clean[k] for k in changed})
                self._bump(obj)
                self._after_write(
                    spec,
                    obj,
                    "upsert",
                    changed,
                    source="conflict_resolution",
                    base_version=base,
                    fields={k: clean[k] for k in changed},
                )
        c.status = "resolved"
        c.resolved_by = self.actor.user_id
        c.resolved_at = utcnow()
        c.resolution = {"strategy": strategy, "fields": sorted(values)}
        self.audit("sync.conflict_resolved", c.entity, c.record_id, {"strategy": strategy})
        return {
            "conflict_id": str(c.id),
            "status": "resolved",
            "version": obj.version,
            "record": self._sync_view(spec, obj),
        }

    def conflict_view(self, c: SyncConflict) -> dict:
        spec = spec_for(c.entity)
        sens = self.actor.can(spec.sensitive_read)
        client = reveal(spec, c.client_data, include_sensitive=sens)
        server = reveal(spec, c.server_data, include_sensitive=sens)
        rows = [
            {"field": f, "client": client.get(f), "server": server.get(f), "conflicting": f in c.fields}
            for f in sorted(set(client) | set(c.fields))
        ]
        return {
            "id": str(c.id),
            "entity": c.entity,
            "record_id": str(c.record_id),
            "status": c.status,
            "reason": c.reason,
            "base_version": c.base_version,
            "server_version": c.server_version,
            "op": c.op,
            "fields": c.fields,
            "comparison": rows,
            "created_at": to_json(c.created_at),
            "resolution": c.resolution,
        }


def _uuid(v) -> uuid.UUID:
    if isinstance(v, uuid.UUID):
        return v
    try:
        return uuid.UUID(str(v))
    except ValueError as exc:
        raise NotFound("Invalid id") from exc
