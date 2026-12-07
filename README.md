# SCHOOL CLERK PRO · સ્કૂલ ક્લાર્ક પ્રો

Multi-tenant education administration, service book, pension and document
automation for school clerks, headmasters, accountants and educational trusts.
It starts with Gujarat and is built so other States can be added. It works offline
on the desktop and syncs to the cloud.

> **Status:** Phase 1, the core platform (backend). The UI, desktop shell and the
> pension, salary and leave modules come next. See [docs/ROADMAP.md](docs/ROADMAP.md)
> for the part-by-part status and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for
> the design.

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
  including subqueries. 8 roles and 23 permissions, school-scoped staff, plan limits,
  and product-owner administration kept separate from customer administration.
* **Offline-first sync.** Client-generated UUIDs, an outbox, idempotent push,
  incremental pull, tombstones, field-level conflict detection, strict review for
  service and financial rules, and a conflict-resolution API. Nothing is marked
  synced until the server confirms it.
* **Security.** Argon2id, rotating refresh tokens, device sessions, optional TOTP
  MFA, lockout and rate limits, Aadhaar/PAN/bank numbers encrypted at rest and
  masked by permission, full revision history, and an audit log.
* **Documents.** Fill Word (DOCX) templates (`{{employee.name_gu}}`,
  `{{basic_pay | words}}`, repeating rows). PDFs come out of headless Chromium with
  correctly shaped Gujarati in an embedded font, and Excel exports have Gujarati
  headers and Indian number grouping. Issued documents are immutable snapshots.

## Quick start (development)

```bash
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev,pdf]"
python -m playwright install chromium          # only needed for PDF output
uvicorn app.asgi:app --reload                  # SQLite in ./data by default
# API docs: http://localhost:8000/api/docs
pytest -q                                      # 71 tests
SCP_TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost/db pytest -q   # same suite on PostgreSQL
```

First calls:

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
backend/app/sync        RecordService (single write path), sync registry, offline client
backend/app/documents   DOCX / XLSX / PDF renderers, Gujarati fonts (SIL OFL)
backend/app/api         FastAPI routers
backend/alembic         database migrations
deploy/                 Nginx config, backup script
docs/                   architecture and roadmap
```

## Important

Calculated salary, pension and service figures are aids for preparation. They are
not official approvals. Every computation response says so, and pension and salary
rules are configuration (effective-dated formulas with GR references), not hard-coded
assumptions.
