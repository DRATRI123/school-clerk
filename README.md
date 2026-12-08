# SCHOOL CLERK PRO · સ્કૂલ ક્લાર્ક પ્રો

Multi-tenant education administration, service book, pension and document
automation for school clerks, headmasters, accountants and educational trusts.
It starts with Gujarat and is built so other States can be added. It works offline
on the desktop and syncs to the cloud.

> **Status:** Phase 1 (core platform), most of Phase 2 (web UI) and first versions of
> all Phase 3 domain modules (pension, leave, salary, school administration, reports,
> document management, workflow) are done. Sample government rules ship as drafts
> marked VERIFY. The desktop shell and Phase 4 (payments, Android) come next. See [docs/ROADMAP.md](docs/ROADMAP.md)
> for the part-by-part status and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for
> the design.

## Start with one click (one computer)

**Windows:** double-click **`START-SchoolClerk.bat`**.
**Linux / macOS:** run `./start.sh`.

The browser opens at <http://127.0.0.1:8765/>. Register the school's account on that
page the first time. Keep the black window open while you work; close it to stop.

* **First run** installs what is needed and takes a few minutes. It needs an
  internet connection and Python 3.12+. Node.js LTS is needed only to build the
  web app once. On Windows, if either is missing the launcher offers to install it
  with `winget`, or opens the download page.
* **Later runs** start in a few seconds.
* **Your data is in the `data` folder** next to the launcher:
  * the database
  * uploaded files
  * the last 10 automatic backups (one per start)
  * `settings.env` with the secret keys
* **Back up the whole `data` folder.** Without `settings.env`, Aadhaar, PAN and
  bank numbers cannot be read.
* The folder can be moved or copied to another computer.
* Options (add after the file name in a terminal):
  * `--port 9000`
  * `--no-browser`
  * `--rebuild`: build the web app again after an update
  * `--no-pdf`: skip the PDF-engine download, about 150 MB
  * `--lan`: let other computers on the office network open it. Only on a
    trusted network.

For a multi-school cloud installation use the production setup below instead.

## What works today

* **Safe formula engine.** Spreadsheet-like formulas with no `eval`, exact
  `Decimal` money math, date and service-period functions, Indian financial year,
  retirement dates by explicit rule, `LOOKUP`/`REFERENCE` with permission checks,
  dependency ordering, circular-reference detection, effective-dated formula
  versions (e.g. DA rates by GR), and a calculation trace for audit.
  ```
  IF(YEARS_BETWEEN(employee.appointment_date, TODAY()) >= 10, "Eligible for review", "Not yet eligible")
  ROUND(PERCENT(basic_pay, da_rate))      SUM(deductions.amount)      SERVICE_PERIOD(joining, retirement, TRUE, "gu")
  ```
* **Dynamic forms.** 30 field types, formulas, conditional visibility, validation,
  dependent dropdowns, repeating tables, and auto-fill from master records
  (`employee.date_of_birth` etc.) with mapping checks.
* **Multi-tenant SaaS core.** Individual, school, organisation and professional
  accounts. Tenant and workspace isolation is enforced in the ORM for every query,
  including subqueries. 8 roles and 56 permissions, school-scoped staff, plan limits,
  and product-owner administration kept separate from customer administration.
* **Offline-first sync.** Client-generated UUIDs, an outbox, idempotent push,
  incremental pull, tombstones, field-level conflict detection, strict review for
  service and financial rules, and a conflict-resolution API. Nothing is marked
  synced until the server confirms it. File contents sync too (hash-checked).
* **Works offline in the browser (PWA).** Installable app with a service worker and
  an on-device store: employee lists, service books, leave accounts, students and
  registers open without a network; new employees, leave applications and register
  entries wait in an outbox ("waiting to sync", provisional numbers) until the server
  confirms them. Sensitive numbers are kept on the device only masked, and the
  device copy is wiped on sign-out.
* **Subscriptions and GST invoices.** Plans, trial, manual or Razorpay payments
  (activated only after server-side verification), gap-free GST invoices with
  amount in words in English and Gujarati, credit notes, renewal reminders. An
  expired subscription keeps data readable and exportable. Prices and GST values
  are DRAFT placeholders (VERIFY). A school's own one-click installation never
  turns read-only.
* **Data portability and DPDP.** Owner-only signed export of a whole workspace
  (records, files, checksums) and restore into a new workspace; data-principal
  requests (access, correction, erasure) with due dates, an access package, and
  erasure approved by a second person that keeps what records must legally retain.
* **Security.** Argon2id, rotating refresh tokens, device sessions, optional TOTP
  MFA, lockout and rate limits, Aadhaar/PAN/bank numbers encrypted at rest and
  masked by permission, full revision history, and an audit log.
* **Documents.** Fill Word (DOCX) templates (`{{employee.name_gu}}`,
  `{{basic_pay | words}}`, repeating rows). PDFs come out of headless Chromium with
  correctly shaped Gujarati in an embedded font, and Excel exports have Gujarati
  headers and Indian number grouping. Issued documents are immutable snapshots.
* **Pension and retirement.** Rules live in **rule packs**: parameters (age, rates,
  ceilings with GR references), inputs auto-filled from the employee and the service
  book, formulas, and a document checklist with "required if" conditions. A pack must
  be approved (by someone other than its last editor) before it can be used, and an
  approved pack is frozen; changes need a new version. Each case is a worksheet:
  qualifying service from the service book (EOL, suspension and similar entries are
  excluded by configuration), pension, commutation, gratuity, family pension, leave
  encashment, missing documents, manual overrides with a mandatory reason, and
  maker-checker verification that freezes the figures. A retirement calendar lists
  who retires when. A **sample Gujarat OPS pack** ships as a draft: every value is
  marked VERIFY and must be checked against the current Rules and GRs before approval.
* **Leave.** A **leave policy** (versioned, approved before use, frozen once approved)
  defines the leave types: credit days and dates, pro-rata credit in the year of
  joining, reduction for extraordinary leave, maximum balance, carry forward,
  half days, Sunday exclusion, debit from another type (commuted leave from half-pay
  leave at double rate), and whether the leave is posted to the service book and
  counts for pension. Each employee's balance is a ledger rebuilt from the policy,
  opening balances, adjustments (with a reason) and approved applications, so every
  figure can be traced. Applications are checked for balance, overlap and limits;
  approval posts an approved service-book entry, and cancellation reverses it. A
  yearly leave register, and the earned-leave balance feeds pension leave encashment.
  The bundled **sample Gujarat leave policy** is a draft to be checked against the
  Gujarat Civil Services (Leave) Rules before approval.
* **Salary.** A **salary pack** (pay matrix, allowance and deduction heads as safe
  formulas with per-head rounding; approved before use, frozen once approved). Monthly
  salary runs per school with no-pay days from approved EOL, overrides with a reason,
  check by a second person and lock; arrear runs (revised minus drawn, head by head);
  register, pay bill (net in words), pay slip, annual statement and XLSX export;
  increment and pay-fixation helpers that post submitted service-book entries, and an
  explicit, audited "apply to employee master" once approved; per-head min/max caps;
  generic bank advice (masked accounts). **Income-tax estimate**: tax packs per
  financial year (old and new regime slabs, 87A rebate with marginal relief,
  surcharge, cess, deduction caps, HRA exemption), verified employee declarations and
  a projection with suggested monthly TDS that is copied into a bill only on request.
  Sample salary and tax packs are DRAFTS with every value marked VERIFY.
* **School administration.** Student master (GR number unique per school, date of
  birth in Gujarati and English words, encrypted Aadhaar), academic years, General
  Register with XLSX export, leaving / bonafide / character certificates (numbered,
  frozen snapshots, duplicates marked, PDF or Word template), daily attendance with a
  monthly register, year-end promotion with class history per academic year, and
  registers: inward/outward (server-numbered), stock, library (accession register,
  loans, overdue), grants (utilisation, reasoned overspend) and inspections
  (compliance points).
* **Reports.** Visual report builder over every entity, compiled onto the same
  tenant-, permission- and school-scoped queries as the rest of the app (no SQL from
  users); filters with relative dates and parameters, group subtotals in Decimal,
  charts, saved reports, XLSX/PDF export, and universal search.
* **Files.** Uploads with versions through a local or S3-compatible storage driver,
  type detection from the bytes, size limits, safe names, inline previews, audited
  downloads, retention policies with a past-retention report (never auto-deletes),
  and attachments on service-book entries.
* **Workflow.** Multi-step approval definitions as data (roles, conditions written as
  formulas, SLA days; approved before use), task inbox with overdue flags, send-back,
  maker-checker, in-app notifications with a bell. Leave applications, service-book
  entries, pension cases and form submissions are decided through the workflow when an
  approved definition exists (the direct approve buttons then defer to it; owner
  bypass is audited), using the same checks as the direct endpoints.
* **Row-level security on every read path.** Records API, sync pull, reports and
  search share one visibility filter: notifications only for their user, private
  reports only for their author, employee-linked and school-linked rows only for the
  member's schools. Certificate and register numbers are assigned by the server, also
  for records created offline.
* **Web app (Gujarati first, English toggle, light/dark).** Sign-up and login with
  MFA, workspace switcher, command palette (Ctrl+K), dashboard with upcoming
  retirements, employee list/profile/edit with masked sensitive fields, service book
  timeline with approval, change history, a formula playground with syntax
  highlighting and live validation, a **drag-and-drop form builder** (palette,
  canvas, properties, undo/redo, live preview computed by the server, calculation
  order and mapping report), Word template upload and document generation, Excel
  export, a sync conflict screen with field-by-field choice, audit log, members,
  signed-in devices and MFA setup. Built as a static export, so the same files serve
  from Nginx, the PWA and the desktop shell.

## Quick start (development)

```bash
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev,pdf]"
python -m playwright install chromium          # only needed for PDF output
uvicorn app.asgi:app --reload                  # SQLite in ./data by default
# API docs: http://localhost:8000/api/docs
pytest -q                                      # 232 tests
SCP_TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost/db pytest -q   # same suite on PostgreSQL
```

Web app (in a second terminal):

```bash
cd frontend
npm install
NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev     # http://localhost:3000
# or the production build, served with an /api proxy like Nginx does:
npm run build && node e2e/serve.mjs                       # http://127.0.0.1:3000
npm run e2e        # end-to-end smoke test (backend on :8000, after npm run build)
```

First API calls:

```bash
curl -X POST localhost:8000/api/v1/auth/register -H 'content-type: application/json' \
  -d '{"email":"clerk@example.com","password":"Str0ng-Passw0rd","full_name":"Clerk","account_type":"school","organization_name":"Shree Vidyalaya"}'
# → access_token, workspace_id. Then send:  Authorization: Bearer <token>   X-Workspace-Id: <workspace_id>
curl localhost:8000/api/v1/formulas/functions     # bilingual function reference
```

## Production (single Ubuntu VPS)

```bash
cp .env.example .env        # set POSTGRES_PASSWORD, SCP_SECRET_KEY, SCP_FIELD_ENCRYPTION_KEY
# put TLS certificates in deploy/certs/ (fullchain.pem, privkey.pem)
docker compose up -d --build   # PostgreSQL, API (runs migrations), Nginx, nightly backups
```

The API refuses to start in production with default secrets.

## Repository layout

```
backend/app/formula     formula language (lexer, parser, evaluator, functions, analysis)
backend/app/forms       form schema, master-field catalogue, computation engine
backend/app/pension     rule-pack schema, case engine, service-book summary, sample pack
backend/app/leave       leave-policy schema, ledger (credits, lapse, debits), sample policy
backend/app/salary      salary-pack schema, bill engine, runs, arrears, increments, sample pack
backend/app/school_admin  dates in words, certificate layouts
backend/app/reports     declarative query model, compiler, outputs
backend/app/files       upload validation (type sniffing, names), retention sample
backend/app/workflow    definitions, engine, completion hooks, notifier
tools/launcher.py       one-click launcher (used by START-SchoolClerk.bat and start.sh)
backend/app/sync        RecordService (single write path), sync registry, offline client
backend/app/documents   DOCX / XLSX / PDF renderers, Gujarati fonts (SIL OFL)
backend/app/api         FastAPI routers
frontend/src/app        Next.js pages (static export; ids in ?id= query params)
frontend/src/components UI kit, app shell, form builder, formula editor
frontend/src/lib        API client (token refresh, workspace header), i18n, session
frontend/e2e            static server with /api proxy, Playwright smoke test
backend/alembic         database migrations
deploy/                 Nginx config, backup script
docs/                   architecture and roadmap
```

## Important

Calculated salary, pension and service figures are aids for preparation. They are
not official approvals. Every computation response says so, and pension and salary
rules are configuration (effective-dated formulas with GR references), not hard-coded
assumptions.
