"""Which entities synchronise, how they serialise, and their conflict policy."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, DateTime, Numeric, Uuid, false, inspect, or_, true

from app.core import crypto
from app.models import (
    AcademicYear,
    AttendanceDay,
    Correspondence,
    CustomFieldDefinition,
    DataRequest,
    DocumentRecord,
    DocumentTemplate,
    DocumentVersion,
    Employee,
    FormDefinition,
    FormSubmission,
    FormulaDefinition,
    Grant,
    GrantExpense,
    Inspection,
    InspectionPoint,
    LeaveAdjustment,
    LeaveApplication,
    LeavePolicy,
    LibraryBook,
    LibraryLoan,
    Notification,
    PensionCase,
    PromotionBatch,
    ReportDefinition,
    RetentionPolicy,
    RulePack,
    SalaryLine,
    SalaryPack,
    SalaryRun,
    School,
    ServiceEvent,
    StockEntry,
    StockItem,
    StockVerification,
    StoredFile,
    Student,
    StudentCertificate,
    StudentEnrolment,
    TaxDeclaration,
    TaxPack,
    WorkflowDefinition,
    WorkflowInstance,
    WorkflowTask,
)
from app.school_admin.numbering import number_certificate, number_correspondence


@dataclass(frozen=True)
class RowVisibility:
    """Row-level read rule, applied by ``RecordService`` on every read path (records API,
    sync pull and push responses, reports, search, conflicts).

    A row is visible to its owner (``owner_field`` equals the current user), to everyone
    with the entity's read permission when ``shared_flag`` is true on the row, and to
    actors holding ``bypass_permission``. ``write_roles`` may also change (not see)
    rows they can see but do not own; everyone else may only change their own rows."""

    owner_field: str
    shared_flag: str | None = None
    bypass_permission: str | None = None
    # on create the owner is the current user (a client cannot create rows for others)
    assign_owner: bool = False
    # only the owner (or these membership roles) may change or delete a visible row
    owner_writes: bool = False
    write_roles: frozenset[str] = frozenset()

    def bypass(self, actor) -> bool:
        return self.bypass_permission is not None and actor.can(self.bypass_permission)

    def clause(self, actor, model):
        """SQL condition for ``model`` (the mapped class or an alias of it)."""
        if self.bypass(actor):
            return true()
        owner = getattr(model, self.owner_field)
        mine = owner == actor.user_id if actor.user_id is not None else false()
        if self.shared_flag:
            return or_(mine, getattr(model, self.shared_flag).is_(True))
        return mine

    def allows(self, actor, values) -> bool:
        """Python check on an ORM object or a serialised snapshot (dict)."""
        if self.bypass(actor):
            return True
        get = values.get if isinstance(values, dict) else lambda f: getattr(values, f, None)
        if self.shared_flag and get(self.shared_flag) is True:
            return True
        owner = get(self.owner_field)
        return actor.user_id is not None and owner is not None and str(owner) == str(actor.user_id)

    def may_write(self, actor, obj) -> bool:
        if not self.owner_writes or self.bypass(actor):
            return True
        owner = getattr(obj, self.owner_field)
        if owner is not None and actor.user_id is not None and str(owner) == str(actor.user_id):
            return True
        return getattr(actor, "role", None) in self.write_roles


SYSTEM_FIELDS = {"id", "tenant_id", "workspace_id", "version", "created_at", "updated_at", "updated_by", "deleted_at"}


@dataclass(frozen=True)
class EntitySpec:
    name: str
    model: type
    # merge: concurrent edits to *different* fields merge automatically.
    # strict: any concurrent server change needs explicit human resolution
    #         (financial, service and pension data).
    policy: str = "merge"
    sensitive: frozenset[str] = frozenset()
    # fields that need extra permission to change
    guarded: dict | None = None
    # Field group treated strictly inside a "merge" entity: if both the device and
    # the server changed any field of this group, a human must decide, so that e.g.
    # basic_pay and pay_level are never merged from two different pay fixations.
    strict_fields: frozenset[str] = frozenset()
    # (field, values): a record whose field holds one of these values is frozen.
    # It can only change through an explicit API transition (e.g. reopening a
    # verified pension case), never by a plain edit or a sync push.
    locked_when: tuple[str, frozenset[str]] | None = None
    # extra permission needed to delete (tombstone) a record, via the API or a sync push
    delete_permission: str | None = None
    # Rows carry school_id and are restricted by Membership.school_ids.
    school_scoped: bool = False
    # Permission that reveals the ``sensitive`` fields (others see them masked).
    sensitive_read: str = "employee.sensitive.read"
    # Field groups that must be unique among the workspace's rows (deleted rows included,
    # matching the database constraint); checked before writing for a clear error.
    unique: tuple[tuple[str, ...], ...] = ()
    # Row-level read rule on top of the read permission (owner-only / private rows).
    visibility: RowVisibility | None = None
    # Rows without school_id are linked to an employee: restrict them by the employee's
    # school when the member is limited to some schools (service book, leave, salary, pension).
    employee_scoped: bool = False
    # school_scoped rows whose school_id is empty are workspace-wide and visible to all.
    school_optional: bool = False
    # Fields that never change after creation (serial numbers, owners).
    immutable: frozenset[str] = frozenset()
    # Server-assigned numbers (cloud only): called as ``assign_numbers(svc, clean)`` when a
    # record is created through any path (API or sync push). It overwrites whatever number
    # the client sent (an offline device only has a provisional one). ``create`` retries
    # with a fresh number when a concurrent writer took the same one.
    assign_numbers: Callable[[Any, dict], None] | None = None

    def is_locked(self, obj) -> bool:
        return self.locked_when is not None and getattr(obj, self.locked_when[0]) in self.locked_when[1]

    @property
    def fields(self) -> list[str]:
        return [c.key for c in inspect(self.model).column_attrs if c.key not in SYSTEM_FIELDS]

    def column_type(self, field: str):
        return inspect(self.model).columns[field].type


EMPLOYEE_FINANCIAL = {"basic_pay", "pay_level", "grade_pay", "pension_scheme", "gpf_number", "pran"}

ENTITIES: dict[str, EntitySpec] = {
    s.name: s
    for s in [
        EntitySpec("school", School),
        EntitySpec(
            "employee",
            Employee,
            sensitive=frozenset({"aadhaar", "pan", "bank_account_number"}),
            guarded={
                **{f: "employee.financial.write" for f in EMPLOYEE_FINANCIAL},
                **{f: "employee.sensitive.write" for f in ("aadhaar", "pan", "bank_account_number")},
            },
            strict_fields=frozenset(EMPLOYEE_FINANCIAL),
            school_scoped=True,
        ),
        EntitySpec("service_event", ServiceEvent, policy="strict", employee_scoped=True),
        EntitySpec("custom_field", CustomFieldDefinition),
        EntitySpec("form_definition", FormDefinition),
        EntitySpec("form_submission", FormSubmission, school_scoped=True, school_optional=True, employee_scoped=True),
        EntitySpec("formula_definition", FormulaDefinition, policy="strict"),
        EntitySpec("document_template", DocumentTemplate),
        EntitySpec(
            "rule_pack",
            RulePack,
            policy="strict",
            guarded={f: "pension.rules.approve" for f in ("status", "approved_by", "approved_at", "approval_note")},
            locked_when=("status", frozenset({"approved", "retired"})),
        ),
        EntitySpec(
            "pension_case",
            PensionCase,
            policy="strict",
            guarded={f: "pension.verify" for f in ("status", "verified_by", "verified_at")},
            locked_when=("status", frozenset({"verified"})),
            employee_scoped=True,
        ),
        EntitySpec(
            "leave_policy",
            LeavePolicy,
            policy="strict",
            guarded={f: "leave.policy.manage" for f in ("status", "approved_by", "approved_at", "approval_note")},
            locked_when=("status", frozenset({"approved", "retired"})),
        ),
        EntitySpec(
            "leave_application",
            LeaveApplication,
            policy="strict",
            guarded={f: "leave.approve" for f in ("status", "decided_by", "decided_at", "service_event_id")},
            locked_when=("status", frozenset({"approved", "rejected", "cancelled"})),
            employee_scoped=True,
        ),
        EntitySpec("leave_adjustment", LeaveAdjustment, policy="strict", employee_scoped=True),
        # Document management: metadata syncs; file bytes stay in the storage driver.
        # sha256/storage_key are fixed at creation; storage_key must be the tenant's content
        # address of sha256 (app/files/blobs.py check), so a row can never point elsewhere.
        EntitySpec(
            "stored_file",
            StoredFile,
            policy="strict",
            delete_permission="file.delete",
            immutable=frozenset({"sha256", "storage_key", "size_bytes"}),
        ),
        EntitySpec("document_record", DocumentRecord, delete_permission="file.delete"),
        EntitySpec("document_version", DocumentVersion, policy="strict", delete_permission="file.delete"),
        EntitySpec(
            "retention_policy",
            RetentionPolicy,
            policy="strict",
            locked_when=("status", frozenset({"approved", "retired"})),
        ),
        EntitySpec(
            "workflow_definition",
            WorkflowDefinition,
            policy="strict",
            guarded={f: "workflow.manage" for f in ("status", "approved_by", "approved_at", "approval_note")},
            locked_when=("status", frozenset({"approved", "retired"})),
        ),
        # Instances, tasks and notifications change only through the workflow engine
        # (app/workflow/engine.py), which writes with the internal "workflow.engine"
        # permission. No role holds it, so a plain edit or a sync push cannot move a task.
        EntitySpec(
            "workflow_instance",
            WorkflowInstance,
            policy="strict",
            locked_when=("status", frozenset({"approved", "rejected", "cancelled"})),
            school_scoped=True,
            school_optional=True,
        ),
        EntitySpec("workflow_task", WorkflowTask, policy="strict", school_scoped=True, school_optional=True),
        # A notification belongs to one user; only the engine (internal permission) sees all.
        EntitySpec(
            "notification",
            Notification,
            visibility=RowVisibility(owner_field="user_id", bypass_permission="workflow.engine"),
            immutable=frozenset({"user_id"}),
        ),
        # Private reports are seen only by their author; shared ones by every report reader,
        # but changed only by the author or an owner/admin (as the reports API allows).
        EntitySpec(
            "report_definition",
            ReportDefinition,
            visibility=RowVisibility(
                owner_field="owner_id",
                shared_flag="shared",
                assign_owner=True,
                owner_writes=True,
                write_roles=frozenset({"owner", "admin"}),
            ),
            immutable=frozenset({"owner_id"}),
        ),
        # --- school administration
        EntitySpec("academic_year", AcademicYear, school_scoped=True, unique=(("school_id", "label"),)),
        EntitySpec(
            "student",
            Student,
            sensitive=frozenset({"aadhaar"}),
            guarded={"aadhaar": "student.sensitive.write"},
            school_scoped=True,
            sensitive_read="student.sensitive.read",
            unique=(("school_id", "gr_number"),),
        ),
        EntitySpec(
            "student_certificate",
            StudentCertificate,
            policy="strict",
            locked_when=("status", frozenset({"issued"})),
            school_scoped=True,
            unique=(("school_id", "kind", "academic_year", "serial_number", "copy_number"),),
            immutable=frozenset(
                {"school_id", "kind", "academic_year", "serial_number", "copy_number", "certificate_number"}
            ),
            assign_numbers=number_certificate,
        ),
        EntitySpec(
            "attendance_day",
            AttendanceDay,
            school_scoped=True,
            unique=(("school_id", "on_date", "standard", "division"),),
        ),
        EntitySpec(
            "correspondence",
            Correspondence,
            school_scoped=True,
            unique=(("school_id", "direction", "register_year", "serial_number"),),
            immutable=frozenset({"school_id", "direction", "register_year", "serial_number"}),
            assign_numbers=number_correspondence,
        ),
        EntitySpec(
            "student_enrolment",
            StudentEnrolment,
            school_scoped=True,
            unique=(("school_id", "student_id", "academic_year"),),
        ),
        EntitySpec(
            "promotion_batch",
            PromotionBatch,
            policy="strict",
            locked_when=("status", frozenset({"applied"})),
            school_scoped=True,
        ),
        EntitySpec("stock_item", StockItem, school_scoped=True),
        EntitySpec("stock_entry", StockEntry, policy="strict", school_scoped=True),
        EntitySpec(
            "stock_verification",
            StockVerification,
            policy="strict",
            school_scoped=True,
            unique=(("school_id", "item_id", "academic_year"),),
        ),
        EntitySpec("library_book", LibraryBook, school_scoped=True, unique=(("school_id", "accession_number"),)),
        EntitySpec("library_loan", LibraryLoan, school_scoped=True),
        EntitySpec("grant", Grant, policy="strict", school_scoped=True),
        EntitySpec("grant_expense", GrantExpense, policy="strict", school_scoped=True),
        EntitySpec("inspection", Inspection, school_scoped=True),
        EntitySpec("inspection_point", InspectionPoint, school_scoped=True),
        EntitySpec(
            "salary_pack",
            SalaryPack,
            policy="strict",
            guarded={f: "salary.rules.manage" for f in ("status", "approved_by", "approved_at", "approval_note")},
            locked_when=("status", frozenset({"approved", "retired"})),
        ),
        EntitySpec(
            "salary_run",
            SalaryRun,
            policy="strict",
            guarded={
                f: "salary.check"
                for f in ("status", "checked_by", "checked_at", "check_note", "locked_by", "locked_at")
            },
            locked_when=("status", frozenset({"checked", "locked"})),
            school_scoped=True,
            school_optional=True,
        ),
        EntitySpec(
            "salary_line",
            SalaryLine,
            policy="strict",
            guarded={"status": "salary.check"},
            locked_when=("status", frozenset({"frozen"})),
            employee_scoped=True,
        ),
        EntitySpec(
            "tax_pack",
            TaxPack,
            policy="strict",
            guarded={f: "salary.tax.manage" for f in ("status", "approved_by", "approved_at", "approval_note")},
            locked_when=("status", frozenset({"approved", "retired"})),
        ),
        EntitySpec(
            "tax_declaration",
            TaxDeclaration,
            policy="strict",
            guarded={f: "salary.check" for f in ("status", "verified_by", "verified_at")},
            locked_when=("status", frozenset({"verified"})),
            unique=(("employee_id", "fy"),),
            employee_scoped=True,
        ),
        # DPDP data-principal requests: status, dates, plan and approval change only
        # through /dpdp endpoints (internal "data.requests.engine" permission).
        EntitySpec(
            "data_request",
            DataRequest,
            policy="strict",
            guarded={
                f: "data.requests.engine"
                for f in (
                    "status",
                    "sla_due_on",
                    "rules_version",
                    "handled_by",
                    "started_at",
                    "completed_at",
                    "refusal_reason",
                    "erasure_plan",
                    "erasure_proposed_by",
                    "erasure_proposed_at",
                    "erasure_approved_by",
                    "erasure_approved_at",
                    "outcome",
                )
            },
            locked_when=("status", frozenset({"completed", "refused"})),
            immutable=frozenset({"subject_entity", "subject_id", "request_type"}),
        ),
    ]
}

# "register.ledger" is internal (no role holds it, like workflow.engine): stock movements and
# grant expenditure are only written through /school endpoints that check the running
# balance (stock never negative, grant overspend needs a reasoned override), never by a
# plain edit or a sync push.
ENTITY_PERMISSIONS = {
    "school": ("school.read", "school.write"),
    "employee": ("employee.read", "employee.write"),
    "service_event": ("service.read", "service.write"),
    "custom_field": ("form.read", "form.design"),
    "form_definition": ("form.read", "form.design"),
    "form_submission": ("form.read", "form.fill"),
    "formula_definition": ("form.read", "formula.manage"),
    "document_template": ("form.read", "document.template"),
    "rule_pack": ("pension.read", "pension.rules.manage"),
    "pension_case": ("pension.read", "pension.write"),
    "leave_policy": ("leave.read", "leave.policy.manage"),
    "leave_application": ("leave.read", "leave.write"),
    "leave_adjustment": ("leave.read", "leave.write"),
    "stored_file": ("file.read", "file.write"),
    "document_record": ("file.read", "file.write"),
    "document_version": ("file.read", "file.write"),
    "retention_policy": ("file.read", "file.retention.manage"),
    "workflow_definition": ("workflow.read", "workflow.manage"),
    "workflow_instance": ("workflow.read", "workflow.engine"),
    "workflow_task": ("workflow.read", "workflow.engine"),
    "notification": ("workflow.read", "workflow.engine"),
    "report_definition": ("report.read", "report.design"),
    "academic_year": ("student.read", "school.write"),
    "student": ("student.read", "student.write"),
    "student_certificate": ("student.read", "certificate.issue"),
    "attendance_day": ("student.read", "attendance.write"),
    "correspondence": ("register.read", "register.write"),
    "student_enrolment": ("student.read", "student.write"),
    "promotion_batch": ("student.read", "student.write"),
    "stock_item": ("register.read", "register.write"),
    "stock_entry": ("register.read", "register.ledger"),
    "stock_verification": ("register.read", "register.write"),
    "library_book": ("register.read", "register.write"),
    "library_loan": ("register.read", "register.write"),
    "grant": ("register.read", "register.ledger"),
    "grant_expense": ("register.read", "register.ledger"),
    "inspection": ("register.read", "register.write"),
    "inspection_point": ("register.read", "register.write"),
    "salary_pack": ("salary.read", "salary.rules.manage"),
    "salary_run": ("salary.read", "salary.write"),
    "salary_line": ("salary.read", "salary.write"),
    "tax_pack": ("salary.read", "salary.tax.manage"),
    "tax_declaration": ("salary.read", "salary.write"),
    "data_request": ("data.requests", "data.requests"),
}

MODEL_SPECS = {s.model: s for s in ENTITIES.values()}


def to_json(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def from_json(spec: EntitySpec, field: str, value):
    if value is None:
        return None
    t = spec.column_type(field)
    if isinstance(t, DateTime):
        return dt.datetime.fromisoformat(value) if isinstance(value, str) else value
    if isinstance(t, Date):
        return dt.date.fromisoformat(value) if isinstance(value, str) else value
    if isinstance(t, Numeric):
        return Decimal(str(value))
    if isinstance(t, Uuid):
        return uuid.UUID(str(value)) if not isinstance(value, uuid.UUID) else value
    return value


def serialize(spec: EntitySpec, obj, *, include_sensitive: bool = True) -> dict:
    data = {
        "id": str(obj.id),
        "version": obj.version,
        "updated_at": to_json(obj.updated_at),
        "deleted_at": to_json(obj.deleted_at),
    }
    for f in spec.fields:
        if f in spec.sensitive and not include_sensitive:
            continue
        data[f] = to_json(getattr(obj, f))
    return data


def protect(spec: EntitySpec, data: dict) -> dict:
    """Encrypt sensitive values before storing a snapshot (revisions, conflicts)."""
    return {k: (crypto.encrypt(v) if k in spec.sensitive and isinstance(v, str) else v) for k, v in data.items()}


def reveal(spec: EntitySpec, data: dict, *, include_sensitive: bool) -> dict:
    out = {}
    for k, v in data.items():
        if k in spec.sensitive:
            if not include_sensitive:
                out[k] = crypto.mask(crypto.decrypt(v)) if isinstance(v, str) else v
                continue
            out[k] = crypto.decrypt(v) if isinstance(v, str) else v
        else:
            out[k] = v
    return out
