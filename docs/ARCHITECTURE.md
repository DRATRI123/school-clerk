# SCHOOL CLERK PRO — Architecture

This document records how the system is built and why. It covers what exists in the
repository today; [ROADMAP.md](ROADMAP.md) covers what comes next.

## 1. One backend, two deployment modes

```
                ┌───────────────────────── Cloud (Ubuntu VPS) ─────────────────────────┐
 Browser/PWA ──►│ Nginx (TLS, rate limit) ──► FastAPI (mode=cloud) ──► PostgreSQL 16   │
                │                                   │                  file storage    │
                └───────────────────────────────────┼──────────────────────────────────┘
                                                    │  HTTPS  /api/v1/sync/push|pull
                ┌───────────────── Desktop (Tauri, Windows) ───────────────────────────┐
                │ UI ──► same FastAPI app (mode=local, sidecar) ──► SQLite + local files│
                │                     └── SyncClient (outbox → push, feed → pull)      │
                └───────────────────────────────────────────────────────────────────────┘
```

The same Python package runs as the multi-user cloud server and as the offline
desktop node (`SCP_DEPLOYMENT_MODE=cloud|local`). Business rules (validation,
formulas, permissions, revision history) live in one place, `RecordService`, so the
desktop app and the server cannot drift apart. This is the "local data-access
abstraction" from the specification: SQLAlchemy 2 with portable column types
(UUID, JSON/JSONB, Numeric) on both databases. CI runs the whole test suite on
SQLite and PostgreSQL.

## 2. Code map (`backend/app`)

| Package | Responsibility |
|---|---|
| `formula/` | Safe formula language: lexer → parser → AST → evaluator, 50+ whitelisted functions, dependency graph, cycle detection |
| `forms/` | Form definition schema (builder output), master-field catalogue, form computation engine, mapping validation |
| `core/` | Settings, database and tenant isolation, encryption, passwords/JWT/TOTP, RBAC, file storage |
| `models/` | SQLAlchemy models: tenancy, domain data, sync bookkeeping, audit |
| `sync/` | `RecordService` (single write path + server sync), entity registry, offline `SyncClient` |
| `documents/` | DOCX template filling, XLSX export, HTML→PDF (Chromium), Indian number formatting |
| `api/` | FastAPI routers: auth, data CRUD, formulas/forms, sync, documents, admin, platform |

## 3. Multi-tenancy and isolation

* **Tenant** = the paying account (individual, school, organisation, professional).
  **Workspace** = an isolated data space inside a tenant. A professional clerk serving
  five schools has five workspaces. An organisation keeps its schools in one workspace
  and restricts staff per school with `Membership.school_ids`.
* Every data row carries `tenant_id` and `workspace_id`.
* **Isolation is enforced inside SQLAlchemy** (`core/db.py`), not in route handlers:
  * a `do_orm_execute` hook inspects every table a statement touches, *including
    subqueries*, and adds `tenant_id = :current AND workspace_id = :current` through
    `with_loader_criteria`;
  * a query on tenant data in a session with no scope raises `TenantScopeError`
    instead of returning everyone's rows;
  * a `before_flush` hook refuses to write an object that belongs to another
    tenant or workspace.
* Only authentication and platform-admin code opens a session with
  `bypass_tenant=True`.
* Rule for contributors: query through ORM entities (`select(Employee)`), never
  through raw `Table` objects or `text()` SQL on tenant tables. The hook cannot
  protect those.
* File storage keys are prefixed `tenant/workspace/…` and validated against path
  traversal.

## 4. Data model principles

* **Master records, not copies.** Forms store values only for fields that are not
  mapped. A mapped field (`source: employee.date_of_birth`) is filled from the master
  at compute time, either as `prefill` (the user may override it) or `live` (always the
  master value, read-only).
* **Issued documents are immutable snapshots.** `GeneratedDocument` stores the exact
  data context (sensitive values encrypted), the file and its SHA-256. Later master
  edits never change an issued document. Regeneration creates a new one.
* **Client-generated UUIDs** let offline devices create records.
* **Tombstones** (`deleted_at`) instead of hard deletes, so deletions sync.
* **Complete revision history** (`record_revisions`): a full snapshot and the
  changed fields for every version, with actor, device and source
  (`api`/`sync`/`conflict_resolution`).
* **Unlimited custom fields:** `custom` JSON on master entities, described by
  `CustomFieldDefinition` and addressable in formulas as `employee.custom.<key>`.

## 5. Formula engine (Part 8)

* No `eval`/`exec`. The parser turns text into an AST of five node types, and only those are interpreted.
  Functions come from an explicit registry, which also produces the bilingual function
  reference for the editor (`GET /formulas/functions`).
* All numbers are `Decimal`. Floats from JSON go through `str` first, so
  `0.1 + 0.2 = 0.3` exactly. `ROUND` is half-up, the convention in government
  calculations, and `MROUND(x, 10)` rounds to the nearest 10 rupees.
* Limits: 5,000 characters, 2,000 AST nodes, nesting depth 60, 20,000 evaluation steps,
  exponent ≤ 1,000, text ≤ 10,000 characters, 10,000 table rows.
* Blank values are an error in arithmetic unless the formula says how to treat them
  (`COALESCE(x, 0)`) or the form opts into `blank_as_zero`. A missing allowance
  never silently becomes zero in a pension figure.
* Dates: completed years/months, Y-M-D service periods (optionally inclusive of both
  ends), month-end clamping, leap years, Indian financial year, and
  `RETIREMENT_DATE` with an explicit rule argument (`MONTH_END`, `BIRTHDAY`,
  `EXACT`). No State rule is assumed silently.
* `LOOKUP`/`REFERENCE` go through a resolver that uses `RecordService`. Permissions,
  school scope and sensitive-field rules therefore apply inside formulas too.
* **Versioned formulas:** `FormulaDefinition` rows have `effective_from`/`effective_to`
  and a GR reference. `GET /formulas/effective/{key}?on=DATE` returns the version in
  force on that date, for DA rate changes and pay revisions.
* Every form computation returns a **trace** (formula, inputs, result) that is stored
  with the submission. The API attaches a notice that figures are for preparation and
  must be verified against the applicable rules.

## 6. Offline-first synchronisation (Part 4)

**Server (`RecordService.push/pull`)**

* Each change carries `change_id` (idempotency key), `entity`, `record_id`, `op`,
  `base_version` (the server version the device last saw) and `changed_fields`.
* If `base_version` equals the current version, the change is applied.
* If it is older, the server computes which fields changed on the server since
  `base_version` (from revision history):
  * `merge` policy: concurrent edits to *different* fields merge automatically;
    overlapping fields with different values produce a **conflict**;
  * `strict` policy (service events, formula definitions): any concurrent server
    change needs a human decision;
  * edit-after-delete and delete-after-edit are conflicts, never silent.
* A conflict stores both versions (sensitive values encrypted), applies **nothing**
  from that change, and waits for a user with `sync.resolve`. The resolver chooses
  `server`, `client`, or `merge` with explicit field values. The API returns a
  field-by-field comparison for the resolution screen.
* `change_log.seq` is the pull cursor. Pull returns the latest state of each changed
  record, including tombstones.
* Each push runs in a savepoint per change, and results are returned only after commit.
* **Row-level visibility.** Every read path (records API, `RecordService.query/get`,
  sync pull and push results, conflicts, report runs including joined relations,
  search) goes through `RecordService.row_filter` / `can_see`, driven by the
  `EntitySpec`: `school_scoped` (+ `school_optional` for workspace-wide rows),
  `employee_scoped` (service book, leave, pension, salary lines and form submissions
  follow the employee's school) and `visibility=RowVisibility(...)` (notifications:
  only their user; report definitions: author, or everyone when `shared`). Pull skips
  hidden rows but its cursor is the last change-log row *scanned*, so pages of hidden
  rows never stall a device; a row the device could read earlier but no longer can
  (a report made private) arrives as `op: "revoke"` without data. Pushes against
  hidden rows are rejected as `not_found` without echoing data; `RowVisibility`
  also makes the owner server-assigned and only owner (or owner/admin role) may change
  a shared report. `immutable` fields (owners, register numbers) never change after
  creation.
* **Server-assigned numbers.** Certificates (LC/BC/CC serial, copy number, number
  text, academic year) and inward/outward entries (register year, serial) are
  numbered by `EntitySpec.assign_numbers` (`app/school_admin/numbering.py`) inside
  `RecordService.create`, for API calls and offline pushes alike; numbers sent by a
  device are provisional and replaced. The school row is locked (`FOR UPDATE`) before
  reading the maximum, and a unique clash (SQLite, or any race) rolls back a savepoint
  and retries with the next number. The push result and the pull return the number,
  and the device adopts it before pulling.

**Device (`SyncClient`)**

* Local edits keep the last server-confirmed `version` and go to `sync_outbox`.
  Repeated edits to one record coalesce.
* `sync()` = check parked conflicts → push → pull. An outbox entry is deleted
  **only** when the server answers `applied`/`merged`, and the device adopts the
  server's version and merged record.
* Network failures leave the queue intact, with exponential backoff (5 s … 15 min).
  `last_success_at` advances only after a fully confirmed run, and each run is kept in
  `sync_state.history`.
* Pull never overwrites a record that still has unconfirmed local changes.

## 7. Security (Part 21)

| Control | Implementation |
|---|---|
| Passwords | Argon2id, strength rules, lockout after 8 failures (15 min) |
| Sessions | 30-min JWT access token bound to a server-side session; rotating refresh tokens stored as SHA-256; per-device session list and revocation; logout revokes |
| MFA | Optional TOTP (RFC 6238), secret stored encrypted |
| Authorisation | 8 built-in roles, 23 permissions, tenant custom roles; field-level guards (pay fields need `employee.financial.write`, Aadhaar/PAN/bank need `employee.sensitive.write`); school-scoped memberships (also applied to employee-linked rows and workflow tasks); row-level visibility (own notifications, private reports) on every read path including sync (§6); maker-checker approval of service entries |
| Sensitive data | Aadhaar, PAN, bank account encrypted at rest (Fernet, rotatable `MultiFernet` keys) in tables, revision history, conflicts, outbox and document snapshots; masked (`••••1234`) for users without `employee.sensitive.read` |
| Input | Pydantic validation, unknown-field rejection, ORM-only SQL, sandboxed autoescaped Jinja2 for HTML templates, storage key validation, upload size limits |
| Transport | Nginx TLS 1.2/1.3, HSTS; security headers and `no-store` on API responses |
| Abuse | Per-IP+email login limiter in the app, plus Nginx `limit_req` on `/auth` |
| Audit | `audit_events` for writes, deletes, conflicts, resolutions, document generation and download, exports, member and platform actions; field names only, never sensitive values |
| Backups | Nightly `pg_dump` and file archive, optional GPG encryption, 14-day retention (`deploy/backup.sh`) |

Known gaps are tracked in the roadmap: encrypting the local SQLite database
(SQLCipher), a Redis-backed rate limiter for multi-worker deployments, DPDP-Act
export/erasure workflows, and automated restore drills.

## 8. Documents (Part 10)

* **DOCX:** clerks design templates in Microsoft Word with `{{employee.name_gu}}`,
  filters (`money`, `amount`, `words`, `date`, `upper`, `gu_digits`), and
  repeating table rows (`{{deductions[].amount}}`). Placeholders split across Word
  runs are handled. Gujarati runs get a complex-script font (default `Nirmala UI`,
  which ships with Windows). Missing fields are reported for mapping verification.
* **PDF:** HTML/Jinja2 templates rendered by headless Chromium. HarfBuzz shapes
  Gujarati conjuncts correctly, which ReportLab cannot do, and the bundled Noto Sans
  Gujarati (SIL OFL) is embedded in every PDF. Supports A4, A3, Letter, Legal, custom
  sizes and orientation, with page numbers in the footer.
* **XLSX:** bilingual headers, Indian digit grouping, `DD/MM/YYYY` dates, totals
  rows, frozen header, print setup. Decimals are written exactly, never via float.

## 9. Dependencies and their purpose

FastAPI/Pydantic (API, validation) · SQLAlchemy/Alembic (portable ORM and
migrations) · psycopg (PostgreSQL) · argon2-cffi (passwords) · PyJWT (access
tokens) · cryptography (field encryption) · python-docx, openpyxl (DOCX/XLSX) ·
Jinja2 (sandboxed HTML templates) · Playwright/Chromium (Gujarati-correct PDF) ·
httpx (sync client). Redis is not used yet. It will be added with background workers
(bulk PDF generation, notifications) and the shared rate limiter.
