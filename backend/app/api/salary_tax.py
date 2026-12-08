"""Salary — income tax (TDS estimate): versioned tax packs per financial year, the
employee's annual declaration, the projection / computation sheet, and copying a
suggested TDS into a draft run's manual TDS head (never automatic, always audited).

Slabs, standard deduction, rebate, surcharge, cess, deduction caps and the HRA rule are
data in an approved, versioned tax pack (app/salary/tax.py). Salary already drawn comes
from locked runs; the remaining months are projected with the salary pack in force.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import uuid
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from openpyxl import load_workbook
from openpyxl.styles import Font
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import or_, select

from app.core.db import utcnow
from app.documents.xlsx_renderer import render_xlsx
from app.models import Employee, SalaryLine, SalaryPack, SalaryRun, TaxDeclaration, TaxPack
from app.salary.engine import compute_bill, dec, fmt
from app.salary.pack import SalaryPackDefinition
from app.salary.tax import (
    NOTICE_EN,
    NOTICE_GU,
    REGIMES,
    ZERO,
    TaxInputs,
    TaxPackDefinition,
    compute_regime,
    suggest_monthly_tds,
)
from app.sync.service import Forbidden, ServiceError

from .deps import WorkspaceContext, workspace_context
from .formulas import _custom_types, make_resolver
from .salary import (
    NoteIn,
    ReasonIn,
    _city,
    _emp_brief,
    _line_run,
    _master,
    _refresh_totals,
    _require_draft,
    _store_line,
    effective_pack,
)

router = APIRouter(prefix="/salary/tax", tags=["salary"])
SAMPLE = Path(__file__).resolve().parent.parent / "salary" / "packs" / "income_tax_fy2025_26_sample.json"


def _notice() -> dict:
    return {"notice_en": NOTICE_EN, "notice_gu": NOTICE_GU}


def _def(definition: dict) -> TaxPackDefinition:
    try:
        return TaxPackDefinition.model_validate(definition)
    except ValidationError as exc:
        errors = json.loads(exc.json(include_url=False))  # JSON-safe (Decimal inputs)
        raise HTTPException(422, detail={"code": "invalid_tax_pack", "errors": errors})


def fy_months(fy: int) -> list[tuple[int, int]]:
    return [(fy, m) for m in range(4, 13)] + [(fy + 1, m) for m in range(1, 4)]


def fy_label(fy: int) -> str:
    return f"{fy}-{str(fy + 1)[2:]}"


# ================================================================== packs
class TaxPackIn(BaseModel):
    key: str = Field(pattern="^[a-z][a-z0-9_]{0,62}$")
    fy: int = Field(ge=2000, le=2100)
    name_en: str = Field(max_length=300)
    name_gu: str | None = Field(None, max_length=300)
    definition: dict


class TaxPackPatch(BaseModel):
    name_en: str | None = Field(None, max_length=300)
    name_gu: str | None = Field(None, max_length=300)
    fy: int | None = Field(None, ge=2000, le=2100)
    definition: dict | None = None
    expected_version: int | None = None


@router.get("/packs")
def list_tax_packs(fy: int | None = None, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    stmt = svc.query("tax_pack").order_by(TaxPack.fy.desc(), TaxPack.key, TaxPack.pack_version.desc())
    if fy:
        stmt = stmt.where(TaxPack.fy == fy)
    return [
        {k: v for k, v in svc.to_dict("tax_pack", p).items() if k != "definition"} | {"fy_label": fy_label(p.fy)}
        for p in ctx.db.scalars(stmt)
    ]


@router.get("/packs/{pack_id}")
def get_tax_pack(pack_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    p = ctx.records.get("tax_pack", pack_id)
    data = ctx.records.to_dict("tax_pack", p) | {"fy_label": fy_label(p.fy)}
    try:
        TaxPackDefinition.model_validate(p.definition)
        data["errors"] = []
    except ValidationError as exc:
        data["errors"] = json.loads(exc.json(include_url=False))
    return data | _notice()


@router.post("/packs", status_code=201)
def create_tax_pack(body: TaxPackIn, ctx: WorkspaceContext = Depends(workspace_context)):
    _def(body.definition)
    p = ctx.records.create("tax_pack", {**body.model_dump(mode="json"), "status": "draft", "pack_version": 1})
    ctx.commit()
    return get_tax_pack(p.id, ctx)


@router.post("/packs/import-sample", status_code=201)
def import_tax_sample(ctx: WorkspaceContext = Depends(workspace_context)):
    """Create a DRAFT tax pack from the bundled FY 2025-26 sample (values marked VERIFY)."""
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    p = ctx.records.create("tax_pack", {**data, "status": "draft", "pack_version": 1})
    ctx.records.audit("tax_pack.import_sample", "tax_pack", p.id, {"key": data["key"], "fy": data["fy"]})
    ctx.commit()
    return get_tax_pack(p.id, ctx)


@router.patch("/packs/{pack_id}")
def update_tax_pack(pack_id: uuid.UUID, body: TaxPackPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    fields = body.model_dump(mode="json", exclude_unset=True)
    expected = fields.pop("expected_version", None)
    if "definition" in fields:
        _def(fields["definition"])
    p = ctx.records.update("tax_pack", pack_id, fields, expected_version=expected)
    ctx.commit()
    return get_tax_pack(p.id, ctx)


@router.post("/packs/{pack_id}/approve")
def approve_tax_pack(pack_id: uuid.UUID, body: NoteIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("salary.tax.manage")
    svc = ctx.records
    p = svc.get("tax_pack", pack_id)
    if p.status != "draft":
        raise Forbidden(f"Only a draft can be approved (this pack is {p.status})")
    _def(p.definition)
    self_approved = p.updated_by == ctx.user.id
    if self_approved and ctx.membership.role != "owner":
        raise Forbidden("A tax pack must be approved by someone other than its last editor")
    p = svc.update(
        "tax_pack",
        pack_id,
        {
            "status": "approved",
            "approved_by": str(ctx.user.id),
            "approved_at": utcnow().isoformat(),
            "approval_note": body.note,
        },
    )
    svc.audit("tax_pack.approve", "tax_pack", p.id, {"self_approved": self_approved, "note": body.note})
    ctx.commit()
    return get_tax_pack(p.id, ctx)


@router.post("/packs/{pack_id}/new-version", status_code=201)
def new_tax_version(pack_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    p = svc.get("tax_pack", pack_id)
    latest = ctx.db.scalars(
        svc.query("tax_pack").where(TaxPack.key == p.key, TaxPack.fy == p.fy).order_by(TaxPack.pack_version.desc())
    ).first()
    n = svc.create(
        "tax_pack",
        {
            "key": p.key,
            "fy": p.fy,
            "pack_version": latest.pack_version + 1,
            "name_en": p.name_en,
            "name_gu": p.name_gu,
            "definition": p.definition,
            "status": "draft",
        },
    )
    ctx.commit()
    return get_tax_pack(n.id, ctx)


@router.post("/packs/{pack_id}/retire")
def retire_tax_pack(pack_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("salary.tax.manage")
    p = ctx.records.update("tax_pack", pack_id, {"status": "retired"}, unlock=True)
    ctx.records.audit("tax_pack.retire", "tax_pack", p.id)
    ctx.commit()
    return get_tax_pack(p.id, ctx)


def approved_tax_pack(ctx: WorkspaceContext, fy: int) -> TaxPack | None:
    stmt = ctx.records.query("tax_pack").where(TaxPack.fy == fy, TaxPack.status == "approved")
    return ctx.db.scalars(stmt.order_by(TaxPack.pack_version.desc())).first()


def _tax_pack(ctx: WorkspaceContext, fy: int, pack_id: uuid.UUID | None) -> TaxPack:
    if pack_id:
        p = ctx.records.get("tax_pack", pack_id)
        if p.fy != fy:
            raise ServiceError("The tax pack is for another financial year", code="wrong_fy")
        return p
    p = approved_tax_pack(ctx, fy)
    if p is None:
        raise ServiceError(
            f"No approved tax pack for FY {fy_label(fy)}. Import the sample under Salary → Income tax and have "
            "it approved.",
            code="no_tax_pack",
        )
    return p


# ============================================================ declarations
class DeclarationIn(BaseModel):
    employee_id: uuid.UUID
    fy: int = Field(ge=2000, le=2100)
    regime: str = Field("new", pattern="^(old|new)$")
    metro: bool = False
    rent_paid: Decimal | None = Field(None, ge=0, le=Decimal("100000000"))
    other_income: Decimal | None = Field(None, ge=0, le=Decimal("1000000000"))
    other_income_note: str | None = Field(None, max_length=1000)
    investments: dict[str, Decimal] = Field(default_factory=dict)
    remarks: str | None = Field(None, max_length=2000)


class DeclarationPatch(BaseModel):
    regime: str | None = Field(None, pattern="^(old|new)$")
    metro: bool | None = None
    rent_paid: Decimal | None = Field(None, ge=0, le=Decimal("100000000"))
    other_income: Decimal | None = Field(None, ge=0, le=Decimal("1000000000"))
    other_income_note: str | None = Field(None, max_length=1000)
    investments: dict[str, Decimal] | None = None
    remarks: str | None = Field(None, max_length=2000)
    expected_version: int | None = None


def _clean_investments(ctx, fy: int, inv: dict[str, Decimal]) -> dict:
    """Amounts must be ≥ 0 and keys must be declared deductions of the FY's tax pack (latest)."""
    p = ctx.db.scalars(
        ctx.records.query("tax_pack")
        .where(TaxPack.fy == fy)
        .order_by(TaxPack.status == "approved", TaxPack.pack_version)
    ).all()
    known = None
    if p:
        try:
            known = {d.key for d in TaxPackDefinition.model_validate(p[-1].definition).deductions if d.declared}
        except ValidationError:
            known = None
    out = {}
    for k, v in inv.items():
        if v is None:
            continue
        if v < 0:
            raise ServiceError(f"'{k}' cannot be negative", code="invalid_value")
        if known is not None and k not in known:
            raise ServiceError(f"'{k}' is not a deduction of the FY {fy_label(fy)} tax pack", code="unknown_deduction")
        out[k] = fmt(v)
    return out


def _decl_view(ctx, d: TaxDeclaration) -> dict:
    return ctx.records.to_dict("tax_declaration", d) | _emp_brief(ctx, d.employee_id) | {"fy_label": fy_label(d.fy)}


@router.get("/declarations")
def list_declarations(
    fy: int | None = None, employee_id: uuid.UUID | None = None, ctx: WorkspaceContext = Depends(workspace_context)
):
    stmt = ctx.records.query("tax_declaration").order_by(TaxDeclaration.fy.desc(), TaxDeclaration.created_at)
    if fy:
        stmt = stmt.where(TaxDeclaration.fy == fy)
    if employee_id:
        stmt = stmt.where(TaxDeclaration.employee_id == employee_id)
    return [_decl_view(ctx, d) for d in ctx.db.scalars(stmt.limit(2000))]


@router.post("/declarations", status_code=201)
def create_declaration(body: DeclarationIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.records.get("employee", body.employee_id)
    fields = body.model_dump(mode="json", exclude={"investments"})
    fields["investments"] = _clean_investments(ctx, body.fy, body.investments)
    d = ctx.records.create("tax_declaration", fields)
    ctx.commit()
    return _decl_view(ctx, d)


@router.get("/declarations/{decl_id}")
def get_declaration(decl_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    return _decl_view(ctx, ctx.records.get("tax_declaration", decl_id))


@router.patch("/declarations/{decl_id}")
def update_declaration(decl_id: uuid.UUID, body: DeclarationPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    d = ctx.records.get("tax_declaration", decl_id)
    fields = body.model_dump(mode="json", exclude_unset=True, exclude={"investments"})
    expected = fields.pop("expected_version", None)
    if body.investments is not None:
        fields["investments"] = _clean_investments(ctx, d.fy, body.investments)
    d = ctx.records.update("tax_declaration", decl_id, fields, expected_version=expected)
    ctx.commit()
    return _decl_view(ctx, d)


@router.post("/declarations/{decl_id}/verify")
def verify_declaration(decl_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    """Second person confirms the declaration against the proofs; it is then frozen."""
    ctx.require("salary.check")
    svc = ctx.records
    d = svc.get("tax_declaration", decl_id)
    if d.status != "draft":
        raise Forbidden(f"Only a draft declaration can be verified (this one is {d.status})")
    self_verified = d.updated_by == ctx.user.id
    if self_verified and ctx.membership.role != "owner":
        raise Forbidden("A declaration must be verified by someone other than the person who entered it")
    d = svc.update(
        "tax_declaration",
        decl_id,
        {"status": "verified", "verified_by": str(ctx.user.id), "verified_at": utcnow().isoformat()},
    )
    svc.audit("tax_declaration.verify", "tax_declaration", d.id, {"self_verified": self_verified})
    ctx.commit()
    return _decl_view(ctx, d)


@router.post("/declarations/{decl_id}/reopen")
def reopen_declaration(decl_id: uuid.UUID, body: ReasonIn, ctx: WorkspaceContext = Depends(workspace_context)):
    ctx.require("salary.check")
    svc = ctx.records
    d = svc.get("tax_declaration", decl_id)
    if d.status != "verified":
        raise Forbidden("Only a verified declaration can be reopened")
    d = svc.update(
        "tax_declaration", decl_id, {"status": "draft", "verified_by": None, "verified_at": None}, unlock=True
    )
    svc.audit("tax_declaration.reopen", "tax_declaration", d.id, {"reason": body.reason})
    ctx.commit()
    return _decl_view(ctx, d)


# ============================================================== projection
def _age_at_fy_end(dob: dt.date | None, fy: int) -> int | None:
    if dob is None:
        return None
    end = dt.date(fy + 1, 3, 31)
    return end.year - dob.year - ((end.month, end.day) < (dob.month, dob.day))


def _locked_lines(ctx, emp_id, fy: int) -> list[tuple[SalaryRun, SalaryLine]]:
    months = fy_months(fy)
    found = ctx.db.execute(
        select(SalaryRun, SalaryLine)
        .join(SalaryLine, SalaryLine.run_id == SalaryRun.id)
        .where(
            SalaryRun.deleted_at.is_(None),
            SalaryLine.deleted_at.is_(None),
            SalaryLine.employee_id == emp_id,
            SalaryRun.status == "locked",
            or_(*[(SalaryRun.year == y) & (SalaryRun.month == m) for y, m in months]),
        )
    ).all()
    order = {ym: i for i, ym in enumerate(months)}
    found.sort(key=lambda rl: (order[(rl[0].year, rl[0].month)], rl[0].kind != "regular"))
    return [(r, ln) for r, ln in found]


def projection_data(
    ctx: WorkspaceContext,
    emp: Employee,
    fy: int,
    tax_pack_id: uuid.UUID | None = None,
    city_class: str | None = None,
) -> dict:
    tp_row = _tax_pack(ctx, fy, tax_pack_id)
    tp = _def(tp_row.definition)
    custom = _custom_types(ctx)
    heads: dict[str, Decimal] = {}
    earning: set[str] = set()
    labels: dict[str, dict] = {}
    rows, warnings = [], []
    deducted = ZERO
    regular_done: set[tuple[int, int]] = set()
    pack_cache: dict = {}

    def add(pack: SalaryPackDefinition, amounts: dict) -> None:
        for h in pack.heads:
            labels.setdefault(h.key, {"key": h.key, "kind": h.kind, "label_en": h.label_en, "label_gu": h.label_gu})
            if h.kind == "earning":
                earning.add(h.key)
            heads[h.key] = heads.get(h.key, ZERO) + (dec(amounts.get(h.key)) or ZERO)

    last_city = None
    for run, line in _locked_lines(ctx, emp.id, fy):
        if run.pack_id not in pack_cache:
            pack_cache[run.pack_id] = SalaryPackDefinition.model_validate(
                ctx.db.get(SalaryPack, run.pack_id).definition
            )
        c = line.computed or {}
        add(pack_cache[run.pack_id], c.get("heads") or {})
        tds = dec((c.get("heads") or {}).get(tp.tds_head)) or ZERO
        deducted += tds
        if run.kind == "regular":
            regular_done.add((run.year, run.month))
            last_city = run.city_class
        rows.append(
            {
                "year": run.year,
                "month": run.month,
                "source": "drawn" if run.kind == "regular" else "arrear",
                "run_id": str(run.id),
                "line_id": str(line.id),
                "gross": (c.get("totals") or {}).get("gross"),
                "tds": fmt(tds),
            }
        )
    projected = [ym for ym in fy_months(fy) if ym not in regular_done]
    for y, m in projected:
        p = effective_pack(ctx, dt.date(y, m, 1))
        if p is None:
            warnings.append({"month": f"{y}-{m:02d}", "code": "no_salary_pack"})
            continue
        pack = SalaryPackDefinition.model_validate(p.definition)
        try:
            city = _city(pack, city_class or last_city)
        except ServiceError:
            city = pack.default_city_class
        master = _master(ctx, pack, emp, y, m, city)
        res = compute_bill(pack, master, {}, {}, resolver=make_resolver(ctx, master), custom_master=custom)
        if not res.ok:
            warnings.append({"month": f"{y}-{m:02d}", "code": "calculation_error", "errors": res.errors})
            continue
        amounts = {k: v for k, v in res.heads.items() if k != tp.tds_head}
        add(pack, amounts)
        rows.append(
            {"year": y, "month": m, "source": "projected", "city_class": city, "gross": res.totals.get("gross")}
        )
    order = {ym: i for i, ym in enumerate(fy_months(fy))}
    rows.sort(key=lambda r: (order[(r["year"], r["month"])], r["source"] == "arrear"))

    decl = ctx.db.scalars(
        ctx.records.query("tax_declaration").where(TaxDeclaration.employee_id == emp.id, TaxDeclaration.fy == fy)
    ).first()
    if decl is None:
        warnings.append({"code": "no_declaration"})
    declared = {k: dec(v) or ZERO for k, v in ((decl.investments if decl else None) or {}).items()}
    unknown = sorted(k for k in declared if tp.deduction(k) is None)
    if unknown:
        warnings.append({"code": "unknown_deductions", "keys": unknown})
    inp = TaxInputs(
        heads=heads,
        earning_heads=earning,
        rent_paid=(decl.rent_paid if decl and decl.rent_paid else ZERO),
        metro=bool(decl and decl.metro),
        other_income=(decl.other_income if decl and decl.other_income else ZERO),
        declared=declared,
        age=_age_at_fy_end(emp.date_of_birth, fy),
    )
    results = {k: compute_regime(tp, k, inp) for k in REGIMES}
    regime = decl.regime if decl else tp.default_regime
    chosen = results[regime]
    months_left = len([r for r in rows if r["source"] == "projected"])
    cheaper = min(REGIMES, key=lambda k: (results[k].total_tax, k != regime))
    return {
        "employee": _emp_brief(ctx, emp.id) | {"id": str(emp.id), "pay_level": emp.pay_level},
        "fy": fy,
        "fy_label": fy_label(fy),
        "age": inp.age,
        "tax_pack": {
            "id": str(tp_row.id),
            "key": tp_row.key,
            "version": tp_row.pack_version,
            "status": tp_row.status,
            "name_en": tp_row.name_en,
            "name_gu": tp_row.name_gu,
            "tds_head": tp.tds_head,
        },
        "declaration": _decl_view(ctx, decl) if decl else None,
        "regime": regime,
        "months": rows,
        "heads": [labels[k] | {"amount": fmt(v)} for k, v in heads.items() if k in labels],
        "results": {k: v.as_dict() for k, v in results.items()},
        "annual_tax": fmt(chosen.total_tax),
        "tds_deducted": fmt(deducted),
        "suggestion": suggest_monthly_tds(tp, chosen.total_tax, deducted, months_left),
        "cheaper_regime": cheaper,
        "draft_lines": _draft_lines(ctx, emp.id, fy),
        "warnings": warnings,
        **_notice(),
    }


def _draft_lines(ctx, emp_id, fy: int) -> list[dict]:
    """Lines of this employee in DRAFT regular runs of the year (where a TDS can be entered)."""
    out = []
    stmt = (
        select(SalaryRun, SalaryLine)
        .join(SalaryLine, SalaryLine.run_id == SalaryRun.id)
        .where(
            SalaryRun.deleted_at.is_(None),
            SalaryLine.deleted_at.is_(None),
            SalaryLine.employee_id == emp_id,
            SalaryRun.status == "draft",
            SalaryRun.kind == "regular",
            or_(*[(SalaryRun.year == y) & (SalaryRun.month == m) for y, m in fy_months(fy)]),
        )
        .order_by(SalaryRun.year, SalaryRun.month)
    )
    for run, line in ctx.db.execute(stmt).all():
        out.append(
            {
                "line_id": str(line.id),
                "run_id": str(run.id),
                "year": run.year,
                "month": run.month,
                "inputs": line.inputs or {},
                "heads": (line.computed or {}).get("heads") or {},
            }
        )
    return out


@router.get("/projection")
def projection(
    employee_id: uuid.UUID,
    fy: int = Query(ge=2000, le=2100),
    tax_pack_id: uuid.UUID | None = None,
    city_class: str | None = Query(None, max_length=10),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    """Annual taxable income and tax under both regimes, and the suggested monthly TDS for
    the remaining months. Nothing is stored or applied."""
    ctx.require("salary.read")
    emp = ctx.records.get("employee", employee_id)
    return projection_data(ctx, emp, fy, tax_pack_id, city_class)


def _union_keys(a: list[dict], b: list[dict]) -> list[str]:
    keys = [x["key"] for x in a]
    for i, x in enumerate(b):
        if x["key"] not in keys:
            prev = b[i - 1]["key"] if i else None
            keys.insert(keys.index(prev) + 1 if prev in keys else len(keys), x["key"])
    return keys


@router.get("/projection.xlsx")
def projection_xlsx(
    employee_id: uuid.UUID,
    fy: int = Query(ge=2000, le=2100),
    tax_pack_id: uuid.UUID | None = None,
    city_class: str | None = Query(None, max_length=10),
    lang: str = Query("gu", pattern="^(gu|en)$"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    """Computation sheet (Form 16 Part B style, both regimes) with a month-wise sheet."""
    ctx.require("salary.read")
    emp = ctx.records.get("employee", employee_id)
    data = projection_data(ctx, emp, fy, tax_pack_id, city_class)
    old, new = data["results"]["old"]["lines"], data["results"]["new"]["lines"]
    by = {"old": {x["key"]: x for x in old}, "new": {x["key"]: x for x in new}}
    rows = []
    for k in _union_keys(old, new):
        meta = by["old"].get(k) or by["new"][k]
        rows.append(
            {
                "particulars": (meta["label_gu"] if lang == "gu" else None) or meta["label_en"],
                "section": meta.get("section"),
                "old": by["old"].get(k, {}).get("amount"),
                "new": by["new"].get(k, {}).get("amount"),
            }
        )
    gu = lang == "gu"
    cols = [
        {"key": "particulars", "label_en": "Particulars", "label_gu": "વિગત"},
        {"key": "section", "label_en": "Section", "label_gu": "કલમ"},
        {"key": "old", "label_en": "Old regime (₹)", "label_gu": "જૂની પદ્ધતિ (₹)", "type": "currency"},
        {"key": "new", "label_en": "New regime (₹)", "label_gu": "નવી પદ્ધતિ (₹)", "type": "currency"},
    ]
    name = (emp.name_gu if gu and emp.name_gu else emp.name_en) or ""
    title = (
        f"આવકવેરા ગણતરી પત્રક (અંદાજ) — {name} — નાણાકીય વર્ષ {data['fy_label']}"
        if gu
        else f"Income-tax computation (estimate) — {name} — FY {data['fy_label']}"
    )
    content = render_xlsx(cols, rows, title=title, lang=lang, sheet_name="Computation")
    wb = load_workbook(io.BytesIO(content))
    ws = wb.active
    r = ws.max_row + 2
    s = data["suggestion"]
    for label, value in (
        ("પસંદ કરેલ પદ્ધતિ" if gu else "Regime chosen", data["regime"]),
        ("વર્ષનો વેરો" if gu else "Tax for the year", data["annual_tax"]),
        ("કપાયેલ TDS" if gu else "TDS already deducted", data["tds_deducted"]),
        ("બાકી મહિના" if gu else "Remaining months", s["months_left"]),
        ("સૂચવેલ માસિક TDS" if gu else "Suggested monthly TDS", s["monthly"]),
    ):
        ws.cell(row=r, column=1, value=label).font = Font(bold=True)
        v = dec(value) if label and isinstance(value, str) and dec(value) is not None else value
        ws.cell(row=r, column=3, value=v)
        r += 1
    ws.cell(row=r + 1, column=1, value=data["notice_gu"] if gu else data["notice_en"])
    m = wb.create_sheet("Months")
    m.append(["માસ" if gu else "Month", "પ્રકાર" if gu else "Source", "કુલ પગાર" if gu else "Gross", "TDS"])
    for row in data["months"]:
        m.append(
            [f"{row['year']}-{row['month']:02d}", row["source"], dec(row.get("gross")), dec(row.get("tds")) or None]
        )
    out = io.BytesIO()
    wb.save(out)
    ctx.records.audit("tax.projection_xlsx", "employee", emp.id, {"fy": fy, "tax_pack_id": data["tax_pack"]["id"]})
    ctx.commit()
    return Response(
        content=out.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="tax-computation-{fy_label(fy)}.xlsx"'},
    )


# =========================================================== apply TDS
class ApplyTdsIn(BaseModel):
    line_id: uuid.UUID
    fy: int = Field(ge=2000, le=2100)
    amount: Decimal = Field(ge=0, le=Decimal("10000000"))
    suggested: str | None = Field(None, max_length=30)  # what the projection showed
    reason: str | None = Field(None, max_length=1000)


@router.post("/apply-tds")
def apply_tds(body: ApplyTdsIn, ctx: WorkspaceContext = Depends(workspace_context)):
    """Copy a TDS amount into a DRAFT run's manual TDS head for one employee. Explicit and
    audited; the run still goes through check and lock."""
    ctx.require("salary.write")
    line, run, pack = _line_run(ctx, body.line_id)
    _require_draft(run)
    p = approved_tax_pack(ctx, body.fy)
    head_key = TaxPackDefinition.model_validate(p.definition).tds_head if p else "income_tax"
    head = pack.head(head_key)
    if head is None or not head.manual:
        raise ServiceError(f"The salary pack has no manual TDS head '{head_key}'", code="no_tds_head")
    if head_key in (line.overrides or {}):
        raise ServiceError("The TDS head of this line is overridden; remove the override first", code="overridden")
    if (run.year, run.month) not in fy_months(body.fy):
        raise ServiceError("The run's month is not in this financial year", code="wrong_fy")
    inputs = dict(line.inputs or {})
    previous = inputs.get(head_key)
    inputs[head_key] = fmt(body.amount)
    ctx.records.update("salary_line", line.id, {"inputs": inputs})
    line = _store_line(ctx, run, line, pack)
    _refresh_totals(ctx, run, pack)
    ctx.records.audit(
        "salary_line.apply_tds",
        "salary_line",
        line.id,
        {
            "employee_id": str(line.employee_id),
            "fy": body.fy,
            "head": head_key,
            "amount": fmt(body.amount),
            "previous": previous,
            "suggested": body.suggested,
            "reason": body.reason,
            "tax_pack_id": str(p.id) if p else None,
        },
    )
    ctx.commit()
    return ctx.records.to_dict("salary_line", line) | _emp_brief(ctx, line.employee_id)
