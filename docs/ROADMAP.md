# SCHOOL CLERK PRO — Delivery roadmap

Status against the 22-part product specification. **Done** means implemented and
covered by automated tests. **Partial** means the backend foundation exists and the
named pieces are missing.

## Phase 1 — Core platform (this release)

| Part | Area | Status | What exists / what is missing |
|---|---|---|---|
| 2 | Architecture | Partial | Backend, migrations, Docker, Nginx, CI, backups done. **Missing:** Next.js frontend, PWA, Tauri shell |
| 3 | Multi-tenant SaaS | Done (backend) | Tenants, workspaces, 4 account types, query-level isolation, RBAC, school scoping, plans and limits, audit. **Missing:** per-tenant export/restore tooling |
| 4 | Offline and sync | Done (engine) | Push/pull, idempotency, tombstones, field-level conflicts, strict entities, resolution API, outbox client with backoff, sync status and history. **Missing:** desktop UI indicator, conflict-resolution screen, browser (PWA) offline store |
| 5 | Data model | Partial | Tenant, Workspace, School, User, Role/Permission, Employee, ServiceEvent, CustomField, Form, FormSubmission, FormulaDefinition, Template, GeneratedDocument, Audit. **Missing:** Student, Guardian, Department/Designation/Subject masters, AcademicYear, SalaryRecord, PayRevision, LeaveRecord, PensionRecord, Nomination |
| 6 | Employee master | Partial | Personal, employment and financial fields, encrypted Aadhaar/PAN/bank, custom fields. **Missing:** structured qualifications, training, exams, awards (use custom fields until then) |
| 7 | Form builder | Partial (backend) | All 30 field types in the schema; formulas, conditional visibility, validation, dependent dropdowns, repeating tables, layout sections and tabs, role-editable fields. **Missing:** drag-and-drop builder UI, undo/redo, file/photo/signature/QR upload handling |
| 8 | Formula engine | Done (backend) | Safe AST engine, 50+ functions, Decimal math, dates, cross-record LOOKUP/REFERENCE with permissions, dependency graph, cycle detection, limits, effective-dated versions, calculation trace, bilingual docs. **Missing:** visual formula builder UI with syntax highlighting |
| 9 | Data mapping | Partial | Master field catalogue, prefill/live mappings, missing-source and type-mismatch detection, mapping report per form. Duplicate destinations cannot occur because field keys are unique. **Missing:** visual mapping UI, conditional and transform mappings |
| 10 | Document designer | Partial | Word (DOCX) templates, HTML→PDF with embedded Gujarati font, XLSX export, page sizes, snapshots. **Missing:** visual drag-and-drop designer, watermarks/QR/barcode elements, PDF template upload, OCR placement |
| 12 | Service book | Partial | Chronological events with order no., authority, details, attachment ids, maker-checker approval, full version history. **Missing:** printable service book template pack, attachment upload |
| 18 | Workflow | Partial | Two-person approval of service entries. **Missing:** configurable multi-step workflow engine, task inbox, notifications |
| 19 | Search | Partial | Employee search by Gujarati/English name, code, designation. **Missing:** universal search, saved filters, query builder |
| 20 | SaaS management | Partial | Plan catalogue (data, not code), trial subscription on sign-up, limits, product-owner endpoints separate from customer admin, tenant suspension. **Missing:** payment gateway (Razorpay), invoices with GST, renewals, usage analytics |
| 21 | Security | Mostly done | See ARCHITECTURE.md §7. **Missing:** SQLCipher for local DB, Redis limiter, DPDP export/erasure workflow, restore drills |

## Phase 2 — Product UI (next)

1. **Next.js + TypeScript + Tailwind + shadcn/ui app** with Gujarati-first i18n,
   light and dark themes, command palette, keyboard shortcuts.
2. Employee master screens, service book timeline, sync status indicator, and a
   conflict-resolution screen built on `GET /sync/conflicts` (the field comparison is
   already provided).
3. **Form builder** (dnd-kit) that saves a `FormDefinitionSchema`, with a live preview
   using `/forms/analyze` and `/forms/{id}/compute`.
4. **Formula editor:** field picker from `/mapping/catalog`, function palette from
   `/formulas/functions`, inline errors from `/formulas/validate`, test values via
   `/formulas/evaluate`.
5. **Tauri desktop shell** (Windows) running the backend as a sidecar in
   `mode=local` against SQLite (SQLCipher), with background `SyncClient` runs and
   signed auto-updates.
6. PWA shell for read-mostly offline use on mobile.

## Phase 3 — Domain modules

* **Pension and retirement (Part 11).** Retirement calendar, eligibility checklist,
  qualifying service worksheet, LPC, gratuity and leave-encashment worksheets, pension
  proposal pack, missing-document detection. Implemented as **rule packs**: versioned,
  effective-dated sets of `FormulaDefinition`s, forms and templates per scheme
  (GPF/OPS, NPS) and per State, with GR references, manual override with reason, and
  approval. Nothing hard-coded.
* **Salary (Part 13).** Pay-matrix tables, salary register and bill, arrears,
  increments, annual statement, built on the formula engine with rounding policies.
* **Leave (Part 14).** Configurable leave types, balances, applications, approval,
  register, posting to the service book.
* **School administration (Part 15).** Student master, GR/admission register, LC,
  bonafide and character certificates, attendance, inward/outward, stock, library,
  grant and inspection registers.
* **Report builder (Part 16).** Visual query builder over the permitted data model,
  with grouping, subtotals, charts, and XLSX/PDF output.
* **Document management (Part 17).** Uploads, versioning, previews, retention
  policies, S3-compatible storage driver.
* **Workflow engine (Part 18).** Configurable steps, task inbox, notifications.

## Phase 4 — Scale and commerce

Redis plus background workers (bulk document generation), payments and invoicing,
usage analytics, Android app, and multi-State rule packs beyond Gujarat.

## Open questions for the product owner

1. Which pension schemes and GRs should the first Gujarat rule pack cover (Gujarat
   Civil Services Pension Rules 2002 / NPS)? Who signs off the rule pack?
2. Pricing for each plan (placeholders are seeded; edit via `/platform/plans`).
3. Payment gateway preference (Razorpay is assumed).
4. The specification text ended at Part 22. Are there further parts?
