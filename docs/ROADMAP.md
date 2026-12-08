# SCHOOL CLERK PRO — Delivery roadmap

Status against the 22-part product specification. **Done** means implemented and
covered by automated tests. **Partial** means the backend foundation exists and the
named pieces are missing.

## Phase 1 — Core platform (this release)

| Part | Area | Status | What exists / what is missing |
|---|---|---|---|
| 2 | Architecture | Partial | Backend, migrations, Docker, Nginx, CI, backups done. Next.js web app done. PWA (manifest, hand-written service worker, IndexedDB offline store) done. **Missing:** Tauri shell |
| 3 | Multi-tenant SaaS | Done (backend) | Tenants, workspaces, 4 account types, query-level isolation, RBAC, school scoping, plans and limits, audit. Per-workspace export (owner only, audited: one ZIP with JSON lines per entity, sensitive fields still encrypted, file blobs, manifest with schema revision/fingerprint and SHA-256 of every member, HMAC signature) and restore into a new, empty workspace (refuses a non-empty target, tampered or unlisted members, another schema or encryption key; ids re-derived per workspace with references rewritten; versions, approvals and numbers kept), `/api/v1/portability`, Settings page. **Missing:** revision history and issued-document snapshots in the export, restore of very large exports in the background |
| 4 | Offline and sync | Done (engine) | Push/pull, idempotency, tombstones, row-level visibility on pull (own notifications, private reports, school scope), server-assigned certificate and register numbers, field-level conflicts, strict entities, resolution API, outbox client with backoff, sync status and history. File content syncs too: a node uploads missing blobs (`PUT /files/blobs/{sha256}`, hash-verified, same size/type checks as uploads, idempotent) before pushing a `stored_file` row, never pushes a row (or its document) without its bytes, and downloads blobs of pulled rows eagerly or on first use (`SyncClient(file_content="eager"|"lazy")`); `/sync/status` counts only the conflicts the user may see. Sync indicator and conflict-resolution screen done. Browser (PWA) offline store over the same push/pull protocol: entity-filtered, masked pulls; offline writes in an outbox; offline leave applications pushed by sync get the same type/day/overlap/balance checks as the API. **Missing:** offline certificate issuance (needs the server snapshot) |
| 5 | Data model | Partial | Tenant, Workspace, School, User, Role/Permission, Employee, ServiceEvent, CustomField, Form, FormSubmission, FormulaDefinition, Template, GeneratedDocument, Audit, RulePack, PensionCase, LeavePolicy, LeaveApplication, LeaveAdjustment, SalaryPack, SalaryRun, SalaryLine, TaxPack, TaxDeclaration. **Missing:** Student, Guardian, Department/Designation/Subject masters, AcademicYear, PayRevision, Nomination |
| 6 | Employee master | Partial | Personal, employment and financial fields, encrypted Aadhaar/PAN/bank, custom fields. **Missing:** structured qualifications, training, exams, awards (use custom fields until then) |
| 7 | Form builder | Partial | All 30 field types in the schema; formulas, conditional visibility, validation, dependent dropdowns, repeating tables, layout sections and tabs, role-editable fields. Drag-and-drop builder with undo/redo and live preview done. **Missing:** tabs/multi-section layout editing in the builder, file/photo/signature/QR upload handling |
| 8 | Formula engine | Done | Safe AST engine, 50+ functions, Decimal math, dates, cross-record LOOKUP/REFERENCE with permissions, dependency graph, cycle detection, limits, effective-dated versions, calculation trace, bilingual docs. Formula editor with highlighting, live validation and function palette done. **Missing:** point-and-click formula builder |
| 9 | Data mapping | Partial | Master field catalogue, prefill/live mappings, missing-source and type-mismatch detection, mapping report per form. Duplicate destinations cannot occur because field keys are unique. **Missing:** visual mapping UI, conditional and transform mappings |
| 10 | Document designer | Partial | Word (DOCX) templates, HTML→PDF with embedded Gujarati font, XLSX export, page sizes, snapshots. **Missing:** visual drag-and-drop designer, watermarks/QR/barcode elements, PDF template upload, OCR placement |
| 12 | Service book | Partial | Chronological events with order no., authority, details, attachment ids, maker-checker approval, full version history, attachment upload (Part 17). **Missing:** printable service book template pack |
| 18 | Workflow | Mostly done | Configurable multi-step workflow definitions (data, versioned, maker-checker approval) per entity type; steps by role (optionally same school), allowed actions, safe-formula conditions, SLA days; instances and tasks with approve/reject/send back/comment, submitter cannot decide (owner exempt, audited); completion hooks for form submissions, leave applications (balance check + service-book posting), service-book entries and pension cases (verify checks), sharing one implementation with the direct endpoints; per workspace, an approved definition switches the direct approve/reject/verify endpoints to 409 `workflow_required` (owner bypass flag, audited), auto-starts the workflow on submit and stops plain edits/sync pushes from setting decision fields; the owner bypass needs a written `bypass_reason` (audited) and has a button on the record pages; a failing hook keeps the task open; workflow status and task link on leave, service-book and pension pages; task inbox with overdue flag; in-app notifications with unread count and a top-bar bell; notifier interface (logging only). **Missing:** auto-start for records created by a sync push (start from the record page instead), email/SMS gateways, SLA escalation, delegation/out-of-office |
| 19 | Search | Partial | Employee search by Gujarati/English name, code, designation. **Missing:** universal search, saved filters, query builder |
| 20 | SaaS management | Mostly done | Plan catalogue (data, not code), trial subscription on sign-up, limits, product-owner endpoints separate from customer admin, tenant suspension. Billing (`app/billing`, `/billing`, `/platform/billing`): payment-provider interface with manual (bank/cheque/UPI reference, confirmed by a second product-owner admin; self-confirm audited) and Razorpay (orders, checkout signature HMAC, payment fetch, signed webhooks; enabled only when `SCP_RAZORPAY_KEY_ID/SECRET` are set) — activation only after server-side verification, idempotent per payment and webhook event; GST invoices (gap-free number per seller and financial year, seller/buyer GSTIN and State, CGST+SGST vs IGST, Decimal amounts, amount in words in English and Gujarati, PDF with HTML fallback), immutable once issued, cancellation by credit note; lifecycle trial → active → grace/expired (reads, billing, exports allowed; other writes 402 `subscription_expired`) → suspended by the product owner (402 `subscription_suspended`), extend/reinstate; pro-rata credit on plan or cycle change (remaining days × daily rate, excess carried forward); renewal reminders 7 and 1 days before expiry as in-app notifications, once each (`python -m app.billing.remind`); Settings → Subscription & billing page. GST rate, SAC, grace days and plan prices are DRAFT placeholders (VERIFY). **Missing:** confirmed prices/GST pack, e-invoicing (IRN) if turnover requires it, Razorpay refunds and subscriptions API, email receipts, usage analytics |
| 21 | Security | Mostly done | See ARCHITECTURE.md §7. DPDP data-principal requests (`data_request`, permission `data.requests`; owner/admin/headmaster): access/correction/erasure about an employee or student, received → in progress → completed/refused with reason, SLA date from a DRAFT rule pack (values VERIFY), access package ZIP (`data.export`), erasure proposed then approved by a second person: personal fields pseudonymised/cleared and scrubbed from revision history, while fields needed by records that must be retained (service book, pension, salary, tax, leave, GR register, certificates) are kept and listed with their retention basis; refused with that basis when nothing can be erased; audited throughout. UI: Settings → Data requests. **Missing:** SQLCipher for local DB, Redis limiter, restore drills, a verified DPDP rule pack (response days, retention bases), erasure inside form submissions, documents and issued-document snapshots (listed for manual review) |

## Phase 2 — Product UI

Done (in `frontend/`, verified by `npm run e2e` against the real backend):

1. Next.js + TypeScript + Tailwind app, Gujarati-first i18n with English toggle,
   light and dark themes, command palette (Ctrl+K), keyboard undo/redo in the builder.
2. Employee list, profile, create/edit (only changed fields are sent, so masked
   values are never written back), service book timeline with maker-checker
   approval, change history, sync status indicator and conflict-resolution screen.
   Pay and pension fields edited on two devices always go to review
   (`strict_fields` on the employee sync spec).
3. Drag-and-drop form builder (dnd-kit) that saves a `FormDefinitionSchema`, checks
   it with `/forms/analyze` before saving, and previews unsaved definitions with the
   new `POST /forms/preview` (optionally filled from a chosen employee).
4. Formula editor with syntax highlighting, inline errors from `/formulas/validate`,
   function palette from `/formulas/functions`, field picker from `/mapping/catalog`,
   and a playground on `/formulas/evaluate`.
5. Documents (DOCX template upload with placeholder check, generation, issued list,
   Excel export), audit log, members, signed-in devices, MFA setup.
6. Installable PWA that works offline: web app manifest (Gujarati/English name, PNG +
   maskable icons drawn by `scripts/make-icons.mjs`), a hand-written `public/sw.js`
   that precaches the whole static export under a per-build cache name
   (`scripts/sw-precache.mjs`, run by `npm run build`), network-first `/api` that never
   caches signed-in answers, and an "update available — reload" prompt; registered in
   production builds only. IndexedDB device copy of the workspace (schools, employees,
   service book, leave policies/applications/adjustments, students, certificates,
   inward/outward register) pulled through `/sync/pull?entities=…&masked=true` on
   sign-in, on reconnect and every minute; Aadhaar/PAN/bank values are only ever stored
   masked and offline forms do not accept them. Offline reads (employee list/profile/
   service book, leave account with the last saved balances, students, registers) show
   "offline — showing data saved on this device at …". Offline writes (employee
   create/edit, leave application, register entry) go to an outbox with device-generated
   UUIDs and are pushed on reconnect; a record shows "waiting to sync" until the push
   answers applied/merged, conflicts link to the conflict screen, server-numbered records
   show a provisional number until synced. The device copy is wiped on sign-out and on a
   workspace switch (with a warning when changes are unsent). Pure sync/outbox logic is
   unit-tested with `npm run test:unit`; `npm run e2e:offline` drives the whole flow.

Still to do in this phase:

* **Tauri desktop shell** (Windows) running the backend as a sidecar in
  `mode=local` against SQLite (SQLCipher), with background `SyncClient` runs and
  signed auto-updates. The static export is ready to be bundled.
* Visual document designer; school, form-submission and service-book print screens.

## Phase 3 — Domain modules

* **Pension and retirement (Part 11) — done (first version).** Rule packs (versioned,
  effective-dated, per scheme and State, GR references, approval with maker-checker,
  frozen once approved), pension case worksheet (qualifying service from the service
  book, pension, commutation, gratuity, family pension, leave encashment), manual
  override with mandatory reason and audit, document checklist with conditions and
  missing-document detection, case verification by a second person (frozen; reopen
  needs a reason), retirement calendar, `{{pension.*}}` values in Word templates.
  API under `/api/v1/pension`, UI under Pension. **Still to do:** a verified Gujarat
  rule pack (the bundled one is a sample marked VERIFY — see open question 1), NPS
  pack, family-pension and death-in-service variants, a commutation table as data, a
  ready-made proposal template pack (LPC, pension forms), and bulk case creation from
  the calendar.
* **Salary (Part 13) — done (first version).** Versioned salary packs with
  maker-checker approval (frozen once approved): 7th-pay matrix (levels × cells) as
  data, allowance/deduction/employer heads (DA, HRA by city class, medical, transport,
  NPS 10%/14%, GPF, CPF, Gujarat professional tax slab, group insurance, TDS and other
  entered heads), each a formula through the safe formula engine with its own rounding
  policy (nearest/up/down to a multiple, or none). Monthly runs per school: bills from
  the employee master and the pack, LWP days prefilled from approved EOL, entered
  monthly inputs, per-head overrides with a mandatory reason (audited); draft →
  checked by a second person → locked, frozen against edits and sync pushes. Arrear
  runs (due under a revised pack minus drawn from locked runs or the earlier pack),
  salary register, pay-bill summary, pay slip, annual statement (April–March), XLSX
  register with Gujarati headings and Indian grouping, and the 1 July increment helper
  (next cell, entered in the service book as a submitted increment). API under
  `/api/v1/salary`, UI under Salary and on the employee profile. Extensions: income-tax
  (TDS) estimate from a versioned, approvable tax pack per financial year (old/new regime
  slabs with age slabs, standard deduction, 87A rebate with marginal relief, surcharge
  with marginal relief, cess, 80C/80D/80CCD(1B)/24(b) caps, HRA least-of-three rule — all
  data; FY 2025-26 sample is a DRAFT marked VERIFY), per-employee annual declaration
  (strict sync, verified by a second person and then frozen), projection from locked
  runs plus months projected with the salary pack, Form-16 Part B style computation
  sheet (screen + XLSX), suggested monthly TDS that a user may copy into a draft bill's
  TDS head (audited, never automatic); optional per-head min/max applied after rounding;
  pay fixation on promotion (notional increments + placement rule as pack data) entered
  in the service book as a submitted entry; an explicit, audited "apply to employee
  master" for approved increment/promotion/pay-fixation entries (needs
  employee.financial.write, checks the pay before); generic bank advice (XLSX/CSV) for
  locked runs with masked account numbers shown only with employee.sensitive.read.
  **Still to do:** a verified Gujarat pack (the bundled one is a sample marked VERIFY,
  with a generated pay matrix), a verified tax pack, month-wise HRA exemption, employer
  NPS u/s 80CCD(2) and perquisites, Form 16 / 24Q returns, per-employee GIS class, real
  bank/ECS file formats, treasury bill formats.
* **Leave (Part 14) — done (first version).** Versioned leave policies with approval
  (frozen once approved) holding the leave types and their credit, cap, carry-forward,
  EOL-reduction, half-day, Sunday-exclusion and debit-from rules. Per-employee ledger
  replayed from the policy, opening balances, reasoned adjustments and approved
  applications. Applications with balance, overlap and limit checks; approve, reject
  and cancel (cancellation reverses the service-book entry); approved leave is posted
  to the service book and non-qualifying leave is excluded from pension service;
  yearly register; EL balance feeds pension leave encashment. API under
  `/api/v1/leave`, UI under Leave and on the employee profile. **Still to do:** a
  verified Gujarat policy (see open question 5), public-holiday calendar, leave
  encashment on LTC/surrender, application workflow through the workflow engine,
  and leave forms/orders as template packs.
* **School administration (Part 15) — done (first version).** School-scoped student
  master (GR number unique per school, Gujarati/English names, parents and guardian,
  date of birth in figures and in Gujarati and English words, caste category,
  religion, encrypted and masked Aadhaar, UDISE+ student ID, admission and current
  standard/division, status). Academic-year master per school. General Register view
  and XLSX export in GR order. Leaving, bonafide and character certificates numbered
  per school, kind and academic year (`LC/2026-27/0001`), frozen once issued with a
  snapshot of the student and school data; one original LC per student (issuing it
  marks the student as left), duplicates keep the number and print "DUPLICATE" with
  the reason. Built-in bilingual layouts printed to PDF with the embedded Gujarati
  font, or the school's own Word template with `{{student.*}}`, `{{school.*}}` and
  `{{certificate.*}}`. Daily attendance per standard/division with holidays and a
  monthly register with daily and per-student totals (XLSX). Inward/outward register
  numbered per school, direction and calendar year, with XLSX export. API under
  `/api/v1/school`, UI under Students, General Register, Attendance and Inward /
  outward. Year-end promotion per standard/division (preview, then one audited
  batch: promote, detain, left, passed out) records a class-enrolment row per
  student per academic year; the attendance marking and the monthly register use
  that history for the month's academic year, and the student profile shows the
  class history. Registers page tabs (school-scoped, `register.read`/`register.write`,
  XLSX with Gujarati headers): stock register (dead stock / consumables; receipts and
  issues with voucher and party, running balance per item, refused if the balance
  would go negative on any date; yearly physical verification against the book
  balance), library (accession number unique per school, issue/return to students or
  staff, overdue list, accession register), grant register (sanction order, expenditure
  with voucher, utilisation balance and certificate data; spending beyond the grant
  needs a written reason, flagged and audited) and inspection register (visits,
  compliance points with status and action taken, open-points list). Stock movements
  and grant entries are written only through the API (internal `register.ledger`
  permission), never by a plain sync push. **Still to do:** a printable utilisation
  certificate layout in the department's format; library fines; offline entry of stock
  and grant movements; student photos and
  document uploads; certificate cancellation; offline-safe serial numbers (devices
  should request numbers from the server); confirmation of the Gujarati number
  spellings and the LC layout against the department's prescribed format (open
  question 6).
* **Report builder (Part 16).** First version done: a declarative JSON query
  (validated with Pydantic, never SQL) over every registered entity, compiled onto
  `RecordService.query` so tenant isolation, read permissions, soft deletes and
  school scope always apply. Columns may reach related records through known
  foreign keys (`employee.name_gu`, `employee.school.name_en`; the related entity
  needs its own read permission). Filters: equals/compare, between, in, contains,
  empty, and relative periods (this month, this/last financial year, next 90 days…),
  with optional run-time parameters. Group by up to three fields with count, sum,
  average, min and max computed exactly in `Decimal`, per-group subtotals, grand
  total and bar/line/pie chart series. Sensitive fields are masked without
  `employee.sensitive.read` and can never be filtered, grouped, sorted or totalled.
  Saved reports (`report_definition`, synced) are private to their author or
  shared with the workspace. XLSX (Gujarati headers, Indian grouping) and PDF
  export; universal search across employees, schools, forms and reports.
  Permissions `report.read` / `report.design`. API under `/api/v1/reports`, UI under
  Reports. **Still to do:** custom (`custom` JSON) fields and computed columns,
  cross-entity joins beyond foreign keys (e.g. employees with their leave totals),
  pivot/cross-tab layout, scheduled reports, report-level permissions beyond
  owner/shared (private definitions are now hidden from other users' devices,
  pulls and searches), and SQL-side aggregation for very large data sets (runs read
  at most 20,000 rows).
* **Document management (Part 17) — done (first version).** Uploads through a
  storage-driver abstraction (local disk or any S3-compatible service; `boto3` is
  optional, `SCP_STORAGE_DRIVER=s3` + `SCP_S3_*`). Content-addressed blobs (SHA-256,
  deduplicated per tenant), documents with title, category, tags, document date and a
  link to an employee, service-book entry, pension case, leave application or school;
  every upload of a document is a new version and old versions stay downloadable.
  Validation: size limit (`SCP_FILE_MAX_BYTES`), allowed types sniffed from the bytes
  (`SCP_FILE_ALLOWED_MIME`; executables, HTML/SVG and macro documents refused whatever
  the name), sanitised file names, no path traversal. Images and PDFs preview inline;
  other types download; every download is audited, permission-checked and
  tenant-scoped. Retention policies are data (category → N years / forever; sample
  schedule shipped as a DRAFT marked VERIFY; maker-checker approval) with a
  past-retention report — it never deletes; deletion is a separate soft, reasoned,
  audited action. Service-book entries take attachments from the employee profile.
  Permissions `file.read/write/delete`, `file.retention.manage`. API under
  `/api/v1/files`, UI under ફાઇલો / Files. File bytes now sync to and from desktop nodes (see Part 4). **Still to do:** restore of soft-deleted
  documents, a verified retention schedule (sample marked VERIFY), virus scanning,
  thumbnails, OCR/full-text search, bulk upload, and attachments on pension cases and
  leave applications in their own screens (the API already accepts those links).
* **Workflow engine (Part 18), next.** Email/SMS notifiers, SLA escalation and reminders, delegation.

## Phase 4 — Scale and commerce

Redis plus background workers (bulk document generation), payments and invoicing,
usage analytics, Android app, and multi-State rule packs beyond Gujarat.

## Open questions for the product owner

1. Which pension schemes and GRs should the first Gujarat rule pack cover (Gujarat
   Civil Services Pension Rules 2002 / NPS)? Who signs off the rule pack? The
   bundled sample needs these values confirmed: superannuation age, years for full
   pension (20 or 33), minimum pension, gratuity ceiling, and the commutation table.
2. Pricing for each plan (placeholders are seeded, exclusive of GST: Individual ₹99/₹999, Clerk Professional ₹499/₹4,999, Single School ₹999/₹9,999, Multi-School ₹4,999/₹49,999 per month/year; edit via `/platform/plans`). Confirm the GST treatment (18%, SAC 997331?), the seller GSTIN and address, the 15-day read-only grace period and whether invoices must be e-invoices (IRN).
3. Payment gateway preference (Razorpay is assumed).
4. The specification text ended at Part 22. Are there further parts?
5. Leave rules: please confirm EL credit (15 days each January and July?), the EL
   maximum (300?), HPL credit, CL count and whether CL excludes Sundays and holidays,
   maternity leave days, and how EOL reduces EL credit. The sample policy uses these
   guesses and is a draft.
6. School certificates: please confirm the prescribed LC format and fields (is Aadhaar
   printed, masked or omitted?), the academic year start (June is assumed when a school
   has no academic-year entry), certificate numbering (per academic year, prefixes
   LC/BC/CC), whether the inward/outward register is numbered per calendar or financial
   year (calendar year is used), and the Gujarati spellings of numbers in words.
