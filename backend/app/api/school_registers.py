"""School registers (Part 15): stock (dead stock / consumables), library, grants and inspections.

Every register is school-scoped and uses ``register.read`` / ``register.write``. Stock
movements and grant entries are ledgers: they are written only here, through a record
service that also holds the internal ``register.ledger`` permission, after the running
balance has been checked (stock never negative; a grant overspend needs a reasoned override).
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import replace
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_

from app.documents.xlsx_renderer import render_xlsx
from app.models import (
    Employee,
    Grant,
    GrantExpense,
    Inspection,
    InspectionPoint,
    LibraryBook,
    LibraryLoan,
    StockEntry,
    StockItem,
    StockVerification,
    Student,
)
from app.sync.service import RecordService, ServiceError

from .deps import WorkspaceContext, workspace_context
from .school_admin import XLSX, _school, year_label

router = APIRouter(prefix="/school", tags=["school registers"])

LEDGER_PERMISSION = "register.ledger"
ZERO = Decimal("0")
GRANT_NOTICE_EN = (
    "Utilisation figures are compiled from the entries in this register. Verify them against the "
    "cash book and vouchers before the utilisation certificate is signed."
)
GRANT_NOTICE_GU = (
    "વપરાશના આંકડા આ રજીસ્ટરની નોંધ પરથી તૈયાર થાય છે. વપરાશ પ્રમાણપત્ર પર સહી કરતાં પહેલાં રોજમેળ અને વાઉચર સાથે ચકાસો."
)


def ledger_records(ctx: WorkspaceContext) -> RecordService:
    """Record service for ledger entities; only after ``register.write`` was checked."""
    ctx.require("register.write")
    actor = replace(ctx.actor, permissions=ctx.actor.permissions | {LEDGER_PERMISSION})
    return RecordService(ctx.db, actor, ctx.settings.deployment_mode)


def _xlsx(ctx: WorkspaceContext, content: bytes, filename: str, entity: str, details: dict) -> Response:
    ctx.records.audit("export.xlsx", entity, None, details)
    ctx.commit()
    return Response(content, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def _title(school: dict, lang: str, en: str, gu: str) -> str:
    name = (school.get("name_gu") if lang == "gu" else school.get("name_en")) or school["name_en"]
    return f"{name} — {gu if lang == 'gu' else en}"


def _col(key: str, en: str, gu: str, type_: str = "text") -> dict:
    return {"key": key, "label_en": en, "label_gu": gu, "type": type_}


def _dec(v) -> Decimal:
    return Decimal(str(v)) if v is not None else ZERO


# ===================================================================== stock
class StockItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID | None = None
    school_id: uuid.UUID
    name_en: str = Field(min_length=1, max_length=200)
    name_gu: str | None = Field(None, max_length=200)
    category: str = Field("consumable", pattern="^(dead_stock|consumable)$")
    unit: str = Field(min_length=1, max_length=30)
    remarks: str | None = Field(None, max_length=2000)


class StockItemPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name_en: str | None = Field(None, min_length=1, max_length=200)
    name_gu: str | None = Field(None, max_length=200)
    category: str | None = Field(None, pattern="^(dead_stock|consumable)$")
    unit: str | None = Field(None, min_length=1, max_length=30)
    remarks: str | None = Field(None, max_length=2000)
    expected_version: int | None = None


class StockEntryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: uuid.UUID
    kind: str = Field(pattern="^(receipt|issue)$")
    entry_date: dt.date
    quantity: Decimal = Field(gt=0, max_digits=14, decimal_places=3)
    rate: Decimal | None = Field(None, ge=0, max_digits=14, decimal_places=2)
    voucher_number: str | None = Field(None, max_length=100)
    party: str | None = Field(None, max_length=300)
    remarks: str | None = Field(None, max_length=2000)


class VerificationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_id: uuid.UUID
    verified_on: dt.date
    physical_quantity: Decimal = Field(ge=0, max_digits=14, decimal_places=3)
    verified_by_name: str | None = Field(None, max_length=200)
    remarks: str | None = Field(None, max_length=2000)


def _entries(ctx: WorkspaceContext, item_ids: list) -> list[StockEntry]:
    if not item_ids:
        return []
    stmt = ctx.records.query("stock_entry").where(StockEntry.item_id.in_(item_ids))
    return list(ctx.db.scalars(stmt.order_by(StockEntry.entry_date, StockEntry.created_at, StockEntry.id)).all())


def _delta(kind: str, quantity) -> Decimal:
    return _dec(quantity) if kind == "receipt" else -_dec(quantity)


def _first_negative(moves: list[tuple[dt.date, str, Decimal]]) -> tuple[dt.date, Decimal] | None:
    """moves are (date, kind, quantity) in register order; the first point the balance is negative."""
    bal = ZERO
    for day, kind, qty in moves:
        bal += _delta(kind, qty)
        if bal < 0:
            return day, bal
    return None


def _balance_on(entries: list[StockEntry], on: dt.date | None = None) -> Decimal:
    return sum((_delta(e.kind, e.quantity) for e in entries if on is None or e.entry_date <= on), ZERO)


def _item_view(ctx: WorkspaceContext, item: StockItem, entries: list[StockEntry]) -> dict:
    d = ctx.records.to_dict("stock_item", item)
    mine = [e for e in entries if e.item_id == item.id]
    d["received"] = str(sum((_dec(e.quantity) for e in mine if e.kind == "receipt"), ZERO))
    d["issued"] = str(sum((_dec(e.quantity) for e in mine if e.kind == "issue"), ZERO))
    d["balance"] = str(_balance_on(mine))
    return d


def _ledger_rows(ctx: WorkspaceContext, entries: list[StockEntry]) -> list[dict]:
    rows, bal = [], {}
    for e in entries:
        bal[e.item_id] = bal.get(e.item_id, ZERO) + _delta(e.kind, e.quantity)
        d = ctx.records.to_dict("stock_entry", e)
        d["received"] = d["quantity"] if e.kind == "receipt" else None
        d["issued"] = d["quantity"] if e.kind == "issue" else None
        d["balance"] = str(bal[e.item_id])
        rows.append(d)
    return rows


@router.get("/stock/items")
def list_stock_items(
    school_id: uuid.UUID,
    category: str | None = Query(None, pattern="^(dead_stock|consumable)$"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    _school(ctx, school_id)
    stmt = ctx.records.query("stock_item").where(StockItem.school_id == school_id)
    if category:
        stmt = stmt.where(StockItem.category == category)
    items = ctx.db.scalars(stmt.order_by(StockItem.category, StockItem.name_en)).all()
    entries = _entries(ctx, [i.id for i in items])
    return [_item_view(ctx, i, entries) for i in items]


@router.post("/stock/items", status_code=201)
def create_stock_item(body: StockItemIn, ctx: WorkspaceContext = Depends(workspace_context)):
    _school(ctx, body.school_id)
    item = ctx.records.create("stock_item", body.model_dump(mode="json", exclude={"id"}), record_id=body.id)
    ctx.commit()
    return _item_view(ctx, item, [])


@router.patch("/stock/items/{item_id}")
def update_stock_item(item_id: uuid.UUID, body: StockItemPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    fields = body.model_dump(mode="json", exclude_unset=True)
    expected = fields.pop("expected_version", None)
    item = ctx.records.update("stock_item", item_id, fields, expected_version=expected)
    ctx.commit()
    return _item_view(ctx, item, _entries(ctx, [item.id]))


@router.get("/stock/items/{item_id}")
def stock_ledger(item_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    item = svc.get("stock_item", item_id)
    entries = _entries(ctx, [item.id])
    verifications = ctx.db.scalars(
        svc.query("stock_verification")
        .where(StockVerification.item_id == item.id)
        .order_by(StockVerification.verified_on.desc())
    ).all()
    out = []
    for v in verifications:
        d = svc.to_dict("stock_verification", v)
        d["difference"] = str(_dec(v.physical_quantity) - _dec(v.book_balance))
        out.append(d)
    return {"item": _item_view(ctx, item, entries), "entries": _ledger_rows(ctx, entries), "verifications": out}


@router.post("/stock/entries", status_code=201)
def create_stock_entry(body: StockEntryIn, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ledger_records(ctx)
    item = svc.get("stock_item", body.item_id)
    _school(ctx, item.school_id)
    if body.entry_date > dt.date.today():
        raise ServiceError("A stock entry cannot be dated in the future", code="invalid_dates")
    entries = _entries(ctx, [item.id])
    moves = [(e.entry_date, e.kind, e.quantity) for e in entries]
    # a same-day entry goes after the day's existing entries
    pos = sum(1 for e in entries if e.entry_date <= body.entry_date)
    moves.insert(pos, (body.entry_date, body.kind, body.quantity))
    negative = _first_negative(moves)
    if negative is not None:
        raise ServiceError(
            f"Stock of this item would fall below zero on {negative[0].isoformat()} (balance {negative[1]})",
            code="negative_stock",
            details={"date": negative[0].isoformat(), "balance": str(negative[1])},
        )
    entry = svc.create(
        "stock_entry",
        {**body.model_dump(mode="json"), "school_id": str(item.school_id)},
    )
    ctx.commit()
    return svc.to_dict("stock_entry", entry)


@router.delete("/stock/entries/{entry_id}")
def delete_stock_entry(entry_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    """Remove a wrong entry; refused if a later issue would then exceed the stock."""
    svc = ledger_records(ctx)
    entry = svc.get("stock_entry", entry_id)
    rest = [e for e in _entries(ctx, [entry.item_id]) if e.id != entry.id]
    negative = _first_negative([(e.entry_date, e.kind, e.quantity) for e in rest])
    if negative is not None:
        raise ServiceError(
            f"Removing this entry would make the stock negative on {negative[0].isoformat()}",
            code="negative_stock",
            details={"date": negative[0].isoformat(), "balance": str(negative[1])},
        )
    svc.delete("stock_entry", entry.id)
    svc.audit("stock.entry.delete", "stock_entry", entry.id, {"kind": entry.kind, "quantity": str(entry.quantity)})
    ctx.commit()
    return {"deleted": True}


@router.post("/stock/verifications", status_code=201)
def create_verification(body: VerificationIn, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    item = svc.get("stock_item", body.item_id)
    _school(ctx, item.school_id)
    book = _balance_on(_entries(ctx, [item.id]), body.verified_on)
    v = svc.create(
        "stock_verification",
        {
            **body.model_dump(mode="json"),
            "school_id": str(item.school_id),
            "academic_year": year_label(ctx, item.school_id, body.verified_on),
            "book_balance": str(book),
        },
    )
    ctx.commit()
    d = svc.to_dict("stock_verification", v)
    d["difference"] = str(_dec(v.physical_quantity) - book)
    return d


@router.get("/stock/export")
def export_stock(
    school_id: uuid.UUID,
    lang: str = Query("gu", pattern="^(gu|en)$"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    """Stock register: every receipt and issue, item by item, with the running balance."""
    school = _school(ctx, school_id)
    items = ctx.db.scalars(
        ctx.records.query("stock_item").where(StockItem.school_id == school_id).order_by(StockItem.name_en)
    ).all()
    by_id = {i.id: i for i in items}
    entries = sorted(_entries(ctx, list(by_id)), key=lambda e: by_id[e.item_id].name_en)  # stable: keeps dates
    rows = []
    for d in _ledger_rows(ctx, entries):
        item = by_id[uuid.UUID(d["item_id"])]
        d["item"] = (item.name_gu or item.name_en) if lang == "gu" else item.name_en
        d["unit"] = item.unit
        d["category"] = {"dead_stock": ("Dead stock", "ડેડ સ્ટોક"), "consumable": ("Consumable", "વપરાશી")}[
            item.category
        ][1 if lang == "gu" else 0]
        rows.append(d)
    cols = [
        _col("item", "Article", "વસ્તુ"),
        _col("category", "Category", "પ્રકાર"),
        _col("unit", "Unit", "એકમ"),
        _col("entry_date", "Date", "તારીખ", "date"),
        _col("voucher_number", "Voucher / bill No.", "વાઉચર / બિલ નં."),
        _col("party", "Supplier / issued to", "પુરવઠાકાર / કોને આપ્યું"),
        _col("received", "Received", "આવક", "decimal"),
        _col("issued", "Issued", "જાવક", "decimal"),
        _col("balance", "Balance", "બાકી", "decimal"),
        _col("remarks", "Remarks", "શેરો"),
    ]
    content = render_xlsx(
        cols, rows, title=_title(school, lang, "Stock register", "સ્ટોક રજીસ્ટર"), lang=lang, sheet_name="Stock"
    )
    return _xlsx(ctx, content, "stock-register.xlsx", "stock_entry", {"register": "stock", "rows": len(rows)})


# =================================================================== library
class BookIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID | None = None
    school_id: uuid.UUID
    accession_number: str = Field(min_length=1, max_length=30)
    accession_date: dt.date | None = None
    title_en: str | None = Field(None, max_length=300)
    title_gu: str | None = Field(None, max_length=300)
    author: str | None = Field(None, max_length=300)
    publisher: str | None = Field(None, max_length=300)
    publication_year: int | None = Field(None, ge=1500, le=2100)
    price: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    isbn: str | None = Field(None, pattern=r"^[0-9Xx\-]{10,17}$")
    category: str | None = Field(None, max_length=100)
    remarks: str | None = Field(None, max_length=2000)


class BookPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accession_number: str | None = Field(None, min_length=1, max_length=30)
    accession_date: dt.date | None = None
    title_en: str | None = Field(None, max_length=300)
    title_gu: str | None = Field(None, max_length=300)
    author: str | None = Field(None, max_length=300)
    publisher: str | None = Field(None, max_length=300)
    publication_year: int | None = Field(None, ge=1500, le=2100)
    price: Decimal | None = Field(None, ge=0, max_digits=12, decimal_places=2)
    isbn: str | None = Field(None, pattern=r"^[0-9Xx\-]{10,17}$")
    category: str | None = Field(None, max_length=100)
    status: str | None = Field(None, pattern="^(available|lost|withdrawn)$")
    remarks: str | None = Field(None, max_length=2000)
    expected_version: int | None = None


class LoanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book_id: uuid.UUID
    borrower_type: str = Field(pattern="^(student|staff)$")
    student_id: uuid.UUID | None = None
    employee_id: uuid.UUID | None = None
    borrower_name: str | None = Field(None, max_length=200)
    issue_date: dt.date
    due_date: dt.date
    remarks: str | None = Field(None, max_length=1000)


class ReturnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    return_date: dt.date
    remarks: str | None = Field(None, max_length=1000)


def _book_sort(b: LibraryBook):
    n = b.accession_number
    return (0, int(n), n) if n.isdigit() else (1, 0, n)


def _open_loans(ctx: WorkspaceContext, school_id=None, book_id=None) -> list[LibraryLoan]:
    stmt = ctx.records.query("library_loan").where(LibraryLoan.return_date.is_(None))
    if school_id:
        stmt = stmt.where(LibraryLoan.school_id == school_id)
    if book_id:
        stmt = stmt.where(LibraryLoan.book_id == book_id)
    return list(ctx.db.scalars(stmt.order_by(LibraryLoan.due_date)).all())


def _loan_view(ctx: WorkspaceContext, loan: LibraryLoan, book: LibraryBook | None, as_of: dt.date) -> dict:
    d = ctx.records.to_dict("library_loan", loan)
    if book is not None:
        d["accession_number"], d["title_en"], d["title_gu"] = book.accession_number, book.title_en, book.title_gu
    end = loan.return_date or as_of
    d["days_overdue"] = max(0, (end - loan.due_date).days)
    d["overdue"] = loan.return_date is None and loan.due_date < as_of
    return d


@router.get("/library/books")
def list_books(
    school_id: uuid.UUID,
    q: str | None = Query(None, max_length=100),
    status: str | None = Query(None, pattern="^(available|issued|lost|withdrawn)$"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    _school(ctx, school_id)
    stmt = ctx.records.query("library_book").where(LibraryBook.school_id == school_id)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(
            or_(
                LibraryBook.title_en.ilike(like),
                LibraryBook.title_gu.ilike(like),
                LibraryBook.author.ilike(like),
                LibraryBook.accession_number == q.strip(),
                LibraryBook.isbn == q.strip(),
            )
        )
    if status:
        stmt = stmt.where(LibraryBook.status == status)
    books = sorted(ctx.db.scalars(stmt).all(), key=_book_sort)
    return [ctx.records.to_dict("library_book", b) for b in books]


@router.post("/library/books", status_code=201)
def create_book(body: BookIn, ctx: WorkspaceContext = Depends(workspace_context)):
    _school(ctx, body.school_id)
    if not (body.title_en or body.title_gu):
        raise ServiceError("A title in Gujarati or English is required", code="invalid_value")
    fields = body.model_dump(mode="json", exclude={"id"})
    fields["accession_number"] = fields["accession_number"].strip()
    b = ctx.records.create("library_book", {**fields, "status": "available"}, record_id=body.id)
    ctx.commit()
    return ctx.records.to_dict("library_book", b)


@router.patch("/library/books/{book_id}")
def update_book(book_id: uuid.UUID, body: BookPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    fields = body.model_dump(mode="json", exclude_unset=True)
    expected = fields.pop("expected_version", None)
    if fields.get("accession_number"):
        fields["accession_number"] = fields["accession_number"].strip()
    if "status" in fields and _open_loans(ctx, book_id=book_id):
        raise ServiceError("The book is issued; take the return first", code="book_issued")
    b = ctx.records.update("library_book", book_id, fields, expected_version=expected)
    ctx.commit()
    return ctx.records.to_dict("library_book", b)


@router.get("/library/loans")
def list_loans(
    school_id: uuid.UUID,
    open_only: bool = False,
    book_id: uuid.UUID | None = None,
    limit: int = Query(200, ge=1, le=2000),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    _school(ctx, school_id)
    stmt = ctx.records.query("library_loan").where(LibraryLoan.school_id == school_id)
    if open_only:
        stmt = stmt.where(LibraryLoan.return_date.is_(None))
    if book_id:
        stmt = stmt.where(LibraryLoan.book_id == book_id)
    loans = ctx.db.scalars(stmt.order_by(LibraryLoan.issue_date.desc()).limit(limit)).all()
    books = {
        b.id: b for b in ctx.db.scalars(ctx.records.query("library_book").where(LibraryBook.school_id == school_id))
    }
    today = dt.date.today()
    return [_loan_view(ctx, ln, books.get(ln.book_id), today) for ln in loans]


@router.post("/library/loans", status_code=201)
def issue_book(body: LoanIn, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    book = svc.get("library_book", body.book_id)
    _school(ctx, book.school_id)
    if book.status != "available" or _open_loans(ctx, book_id=book.id):
        raise ServiceError("This book is not available for issue", code="book_not_available")
    if body.due_date < body.issue_date:
        raise ServiceError("The due date is before the issue date", code="invalid_dates")
    name = body.borrower_name
    if body.borrower_type == "student":
        if not body.student_id:
            raise ServiceError("Choose the student", code="invalid_value")
        st: Student = svc.get("student", body.student_id)
        if st.school_id != book.school_id:
            raise ServiceError("The student is not of this school", code="invalid_value")
        if st.status != "studying":
            raise ServiceError("The student is not studying in the school", code="not_studying")
        name = name or st.name_gu or st.name_en
    elif body.employee_id:
        emp: Employee = svc.get("employee", body.employee_id)
        name = name or emp.name_gu or emp.name_en
    if not name:
        raise ServiceError("The borrower's name is required", code="invalid_value")
    loan = svc.create(
        "library_loan",
        {
            **body.model_dump(mode="json", exclude={"borrower_name"}),
            "school_id": str(book.school_id),
            "borrower_name": name,
            "student_id": str(body.student_id) if body.borrower_type == "student" else None,
            "employee_id": str(body.employee_id) if body.borrower_type == "staff" and body.employee_id else None,
        },
    )
    svc.update("library_book", book.id, {"status": "issued"})
    ctx.commit()
    return _loan_view(ctx, loan, book, dt.date.today())


@router.post("/library/loans/{loan_id}/return")
def return_book(loan_id: uuid.UUID, body: ReturnIn, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    loan = svc.get("library_loan", loan_id)
    if loan.return_date is not None:
        raise ServiceError("This book was already returned", code="already_returned")
    if body.return_date < loan.issue_date:
        raise ServiceError("The return date is before the issue date", code="invalid_dates")
    fields = {"return_date": body.return_date.isoformat()}
    if body.remarks:
        fields["remarks"] = body.remarks
    loan = svc.update("library_loan", loan.id, fields)
    book = svc.get("library_book", loan.book_id)
    if book.status == "issued":
        svc.update("library_book", book.id, {"status": "available"})
    ctx.commit()
    return _loan_view(ctx, loan, book, dt.date.today())


@router.get("/library/overdue")
def overdue_books(
    school_id: uuid.UUID,
    as_of: dt.date | None = None,
    ctx: WorkspaceContext = Depends(workspace_context),
):
    _school(ctx, school_id)
    as_of = as_of or dt.date.today()
    loans = [ln for ln in _open_loans(ctx, school_id=school_id) if ln.due_date < as_of]
    books = {
        b.id: b for b in ctx.db.scalars(ctx.records.query("library_book").where(LibraryBook.school_id == school_id))
    }
    return {"as_of": as_of.isoformat(), "items": [_loan_view(ctx, ln, books.get(ln.book_id), as_of) for ln in loans]}


@router.get("/library/export")
def export_accession_register(
    school_id: uuid.UUID,
    lang: str = Query("gu", pattern="^(gu|en)$"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    school = _school(ctx, school_id)
    books = sorted(
        ctx.db.scalars(ctx.records.query("library_book").where(LibraryBook.school_id == school_id)).all(),
        key=_book_sort,
    )
    status_gu = {"available": "ઉપલબ્ધ", "issued": "આપેલ", "lost": "ખોવાયેલ", "withdrawn": "રદ"}
    rows = []
    for b in books:
        d = ctx.records.to_dict("library_book", b)
        d["status"] = status_gu.get(b.status, b.status) if lang == "gu" else b.status
        rows.append(d)
    cols = [
        _col("accession_number", "Accession No.", "પરિગ્રહણ નં."),
        _col("accession_date", "Date", "તારીખ", "date"),
        _col("title_gu", "Title (Gujarati)", "પુસ્તકનું નામ"),
        _col("title_en", "Title", "પુસ્તકનું નામ (અંગ્રેજી)"),
        _col("author", "Author", "લેખક"),
        _col("publisher", "Publisher", "પ્રકાશક"),
        _col("publication_year", "Year", "પ્રકાશન વર્ષ", "number"),
        _col("isbn", "ISBN", "ISBN"),
        _col("price", "Price", "કિંમત", "currency"),
        _col("status", "Status", "સ્થિતિ"),
        _col("remarks", "Remarks", "શેરો"),
    ]
    content = render_xlsx(
        cols,
        rows,
        title=_title(school, lang, "Library accession register", "પુસ્તકાલય પરિગ્રહણ રજીસ્ટર"),
        lang=lang,
        totals=["price"],
        sheet_name="Accession",
    )
    return _xlsx(ctx, content, "accession-register.xlsx", "library_book", {"register": "library", "rows": len(rows)})


# ==================================================================== grants
class GrantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID | None = None
    school_id: uuid.UUID
    scheme: str = Field(min_length=1, max_length=300)
    financial_year: str | None = Field(None, pattern=r"^\d{4}-\d{2}$")
    sanction_order_number: str = Field(min_length=1, max_length=100)
    sanction_date: dt.date
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    received_date: dt.date | None = None
    purpose: str | None = Field(None, max_length=2000)
    remarks: str | None = Field(None, max_length=2000)


class GrantPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scheme: str | None = Field(None, min_length=1, max_length=300)
    financial_year: str | None = Field(None, pattern=r"^\d{4}-\d{2}$")
    sanction_order_number: str | None = Field(None, min_length=1, max_length=100)
    sanction_date: dt.date | None = None
    amount: Decimal | None = Field(None, gt=0, max_digits=14, decimal_places=2)
    received_date: dt.date | None = None
    purpose: str | None = Field(None, max_length=2000)
    remarks: str | None = Field(None, max_length=2000)
    expected_version: int | None = None


class ExpenseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expense_date: dt.date
    voucher_number: str = Field(min_length=1, max_length=100)
    particulars: str = Field(min_length=1, max_length=2000)
    payee: str | None = Field(None, max_length=300)
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    override_reason: str | None = Field(None, max_length=2000)


def _expenses(ctx: WorkspaceContext, grant_ids: list) -> list[GrantExpense]:
    if not grant_ids:
        return []
    stmt = ctx.records.query("grant_expense").where(GrantExpense.grant_id.in_(grant_ids))
    return list(ctx.db.scalars(stmt.order_by(GrantExpense.expense_date, GrantExpense.created_at)).all())


def _grant_view(ctx: WorkspaceContext, g: Grant, expenses: list[GrantExpense]) -> dict:
    d = ctx.records.to_dict("grant", g)
    spent = sum((_dec(e.amount) for e in expenses if e.grant_id == g.id), ZERO)
    d["spent"], d["balance"] = str(spent), str(_dec(g.amount) - spent)
    d["overspent"] = spent > _dec(g.amount)
    return d


@router.get("/grants")
def list_grants(
    school_id: uuid.UUID,
    financial_year: str | None = Query(None, pattern=r"^\d{4}-\d{2}$"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    _school(ctx, school_id)
    stmt = ctx.records.query("grant").where(Grant.school_id == school_id)
    if financial_year:
        stmt = stmt.where(Grant.financial_year == financial_year)
    grants = ctx.db.scalars(stmt.order_by(Grant.sanction_date.desc())).all()
    expenses = _expenses(ctx, [g.id for g in grants])
    return [_grant_view(ctx, g, expenses) for g in grants]


@router.post("/grants", status_code=201)
def create_grant(body: GrantIn, ctx: WorkspaceContext = Depends(workspace_context)):
    _school(ctx, body.school_id)
    svc = ledger_records(ctx)
    g = svc.create("grant", body.model_dump(mode="json", exclude={"id"}), record_id=body.id)
    ctx.commit()
    return _grant_view(ctx, g, [])


@router.get("/grants/export")
def export_grants(
    school_id: uuid.UUID,
    lang: str = Query("gu", pattern="^(gu|en)$"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    school = _school(ctx, school_id)
    grants = ctx.db.scalars(
        ctx.records.query("grant").where(Grant.school_id == school_id).order_by(Grant.sanction_date)
    ).all()
    expenses = _expenses(ctx, [g.id for g in grants])
    rows = [_grant_view(ctx, g, expenses) for g in grants]
    cols = [
        _col("scheme", "Scheme", "યોજના"),
        _col("financial_year", "Financial year", "નાણાકીય વર્ષ"),
        _col("sanction_order_number", "Sanction order No.", "મંજૂરી હુકમ નં."),
        _col("sanction_date", "Sanction date", "મંજૂરી તારીખ", "date"),
        _col("received_date", "Received on", "મળ્યા તારીખ", "date"),
        _col("amount", "Grant", "ગ્રાન્ટ રકમ", "currency"),
        _col("spent", "Expenditure", "ખર્ચ", "currency"),
        _col("balance", "Balance", "બાકી", "currency"),
        _col("remarks", "Remarks", "શેરો"),
    ]
    content = render_xlsx(
        cols,
        rows,
        title=_title(school, lang, "Grant register", "ગ્રાન્ટ રજીસ્ટર"),
        lang=lang,
        totals=["amount", "spent", "balance"],
        sheet_name="Grants",
    )
    return _xlsx(ctx, content, "grant-register.xlsx", "grant", {"register": "grant", "rows": len(rows)})


@router.get("/grants/{grant_id}")
def grant_utilisation(grant_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    """Grant with its expenditure: the data for the utilisation certificate."""
    g = ctx.records.get("grant", grant_id)
    school = _school(ctx, g.school_id)
    expenses = _expenses(ctx, [g.id])
    running, rows = ZERO, []
    for e in expenses:
        running += _dec(e.amount)
        d = ctx.records.to_dict("grant_expense", e)
        d["cumulative"] = str(running)
        rows.append(d)
    return {
        "school": school,
        "grant": _grant_view(ctx, g, expenses),
        "expenses": rows,
        "notice_en": GRANT_NOTICE_EN,
        "notice_gu": GRANT_NOTICE_GU,
    }


@router.patch("/grants/{grant_id}")
def update_grant(grant_id: uuid.UUID, body: GrantPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ledger_records(ctx)
    fields = body.model_dump(mode="json", exclude_unset=True)
    expected = fields.pop("expected_version", None)
    if body.amount is not None:
        spent = sum((_dec(e.amount) for e in _expenses(ctx, [grant_id])), ZERO)
        if body.amount < spent:
            raise ServiceError(
                f"Expenditure of {spent} is already booked against this grant",
                code="exceeds_grant",
                details={"spent": str(spent)},
            )
    g = svc.update("grant", grant_id, fields, expected_version=expected)
    ctx.commit()
    return _grant_view(ctx, g, _expenses(ctx, [g.id]))


@router.post("/grants/{grant_id}/expenses", status_code=201)
def add_expense(grant_id: uuid.UUID, body: ExpenseIn, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ledger_records(ctx)
    g = svc.get("grant", grant_id)
    _school(ctx, g.school_id)
    spent = sum((_dec(e.amount) for e in _expenses(ctx, [g.id])), ZERO)
    available = _dec(g.amount) - spent
    over = body.amount > available
    reason = (body.override_reason or "").strip()
    if over and len(reason) < 10:
        raise ServiceError(
            f"This expenditure exceeds the unspent grant of {available}; record the reason to override",
            code="exceeds_grant",
            details={"available": str(available), "amount": str(body.amount)},
        )
    fields = body.model_dump(mode="json")
    fields["override_reason"] = reason if over else None
    e = svc.create(
        "grant_expense", {**fields, "school_id": str(g.school_id), "grant_id": str(g.id), "over_grant": over}
    )
    if over:
        svc.audit(
            "grant.overspend_override",
            "grant_expense",
            e.id,
            {"grant_id": str(g.id), "available": str(available), "amount": str(body.amount), "reason": reason},
        )
    ctx.commit()
    return svc.to_dict("grant_expense", e)


@router.delete("/grant-expenses/{expense_id}")
def delete_expense(expense_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ledger_records(ctx)
    e = svc.get("grant_expense", expense_id)
    svc.delete("grant_expense", e.id)
    svc.audit("grant.expense.delete", "grant_expense", e.id, {"amount": str(e.amount), "voucher": e.voucher_number})
    ctx.commit()
    return {"deleted": True}


@router.get("/grants/{grant_id}/export")
def export_grant_utilisation(
    grant_id: uuid.UUID,
    lang: str = Query("gu", pattern="^(gu|en)$"),
    ctx: WorkspaceContext = Depends(workspace_context),
):
    data = grant_utilisation(grant_id, ctx)
    g = data["grant"]
    cols = [
        _col("expense_date", "Date", "તારીખ", "date"),
        _col("voucher_number", "Voucher No.", "વાઉચર નં."),
        _col("particulars", "Particulars", "વિગત"),
        _col("payee", "Paid to", "કોને ચૂકવ્યા"),
        _col("amount", "Amount", "રકમ", "currency"),
        _col("cumulative", "Total spent", "કુલ ખર્ચ", "currency"),
        _col("override_reason", "Over-grant reason", "ગ્રાન્ટ ઉપરાંત ખર્ચનું કારણ"),
    ]
    head = f"{g['scheme']} ({g['sanction_order_number']}) — "
    head += f"{'ગ્રાન્ટ' if lang == 'gu' else 'Grant'} {g['amount']}, "
    head += f"{'બાકી' if lang == 'gu' else 'Balance'} {g['balance']}"
    title = _title(data["school"], lang, "Grant utilisation", "ગ્રાન્ટ વપરાશ") + " — " + head
    content = render_xlsx(cols, data["expenses"], title=title, lang=lang, totals=["amount"], sheet_name="Utilisation")
    return _xlsx(
        ctx, content, "grant-utilisation.xlsx", "grant", {"register": "grant_utilisation", "grant_id": str(grant_id)}
    )


# =============================================================== inspections
class InspectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID | None = None
    school_id: uuid.UUID
    visit_date: dt.date
    officer_name: str = Field(min_length=1, max_length=200)
    designation: str | None = Field(None, max_length=200)
    purpose: str | None = Field(None, max_length=300)
    remarks: str | None = Field(None, max_length=8000)
    points: list[str] = Field(default_factory=list, max_length=200)


class InspectionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    visit_date: dt.date | None = None
    officer_name: str | None = Field(None, min_length=1, max_length=200)
    designation: str | None = Field(None, max_length=200)
    purpose: str | None = Field(None, max_length=300)
    remarks: str | None = Field(None, max_length=8000)
    expected_version: int | None = None


class PointIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    point: str = Field(min_length=1, max_length=4000)


class PointPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    point: str | None = Field(None, min_length=1, max_length=4000)
    status: str | None = Field(None, pattern="^(open|in_progress|complied)$")
    action_taken: str | None = Field(None, max_length=4000)
    compliance_date: dt.date | None = None
    expected_version: int | None = None


def _points(ctx: WorkspaceContext, inspection_ids: list) -> list[InspectionPoint]:
    if not inspection_ids:
        return []
    stmt = ctx.records.query("inspection_point").where(InspectionPoint.inspection_id.in_(inspection_ids))
    return list(ctx.db.scalars(stmt.order_by(InspectionPoint.serial)).all())


def _inspection_view(ctx: WorkspaceContext, i: Inspection, points: list[InspectionPoint]) -> dict:
    d = ctx.records.to_dict("inspection", i)
    mine = [p for p in points if p.inspection_id == i.id]
    d["points_total"] = len(mine)
    d["points_open"] = sum(1 for p in mine if p.status != "complied")
    return d


def _add_point(ctx: WorkspaceContext, i: Inspection, text: str, serial: int) -> InspectionPoint:
    return ctx.records.create(
        "inspection_point",
        {
            "school_id": str(i.school_id),
            "inspection_id": str(i.id),
            "serial": serial,
            "point": text.strip(),
            "status": "open",
        },
    )


@router.get("/inspections")
def list_inspections(school_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    _school(ctx, school_id)
    rows = ctx.db.scalars(
        ctx.records.query("inspection").where(Inspection.school_id == school_id).order_by(Inspection.visit_date.desc())
    ).all()
    points = _points(ctx, [i.id for i in rows])
    return [_inspection_view(ctx, i, points) for i in rows]


@router.post("/inspections", status_code=201)
def create_inspection(body: InspectionIn, ctx: WorkspaceContext = Depends(workspace_context)):
    _school(ctx, body.school_id)
    if body.visit_date > dt.date.today():
        raise ServiceError("The visit date is in the future", code="invalid_dates")
    i = ctx.records.create("inspection", body.model_dump(mode="json", exclude={"id", "points"}), record_id=body.id)
    texts = [t for t in body.points if t.strip()]
    points = [_add_point(ctx, i, t, n) for n, t in enumerate(texts, start=1)]
    ctx.commit()
    return _inspection_view(ctx, i, points)


def _open_points(ctx: WorkspaceContext, school_id) -> list[dict]:
    inspections = {
        i.id: i for i in ctx.db.scalars(ctx.records.query("inspection").where(Inspection.school_id == school_id)).all()
    }
    pts = [p for p in _points(ctx, list(inspections)) if p.status != "complied"]
    today = dt.date.today()
    out = []
    for p in pts:
        i = inspections[p.inspection_id]
        d = ctx.records.to_dict("inspection_point", p)
        d.update(
            visit_date=i.visit_date.isoformat(),
            officer_name=i.officer_name,
            designation=i.designation,
            days_open=(today - i.visit_date).days,
        )
        out.append(d)
    return sorted(out, key=lambda d: (d["visit_date"], d["serial"]))


@router.get("/inspections/open-points")
def open_points(school_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    _school(ctx, school_id)
    return _open_points(ctx, school_id)


@router.get("/inspections/export")
def export_inspections(
    school_id: uuid.UUID,
    lang: str = Query("gu", pattern="^(gu|en)$"),
    open_only: bool = False,
    ctx: WorkspaceContext = Depends(workspace_context),
):
    school = _school(ctx, school_id)
    inspections = ctx.db.scalars(
        ctx.records.query("inspection").where(Inspection.school_id == school_id).order_by(Inspection.visit_date)
    ).all()
    points = _points(ctx, [i.id for i in inspections])
    status_gu = {"open": "બાકી", "in_progress": "કાર્યવાહી ચાલુ", "complied": "પૂર્તતા થઈ"}
    rows = []
    for i in inspections:
        mine = [p for p in points if p.inspection_id == i.id and (not open_only or p.status != "complied")]
        base = {
            "visit_date": i.visit_date.isoformat(),
            "officer_name": i.officer_name,
            "designation": i.designation,
            "inspection_remarks": i.remarks,
        }
        if not mine and not open_only:
            rows.append(base)
        for p in mine:
            rows.append(
                {
                    **base,
                    "serial": p.serial,
                    "point": p.point,
                    "status": status_gu.get(p.status, p.status) if lang == "gu" else p.status,
                    "action_taken": p.action_taken,
                    "compliance_date": p.compliance_date.isoformat() if p.compliance_date else None,
                }
            )
    cols = [
        _col("visit_date", "Visit date", "મુલાકાત તારીખ", "date"),
        _col("officer_name", "Officer", "અધિકારીનું નામ"),
        _col("designation", "Designation", "હોદ્દો"),
        _col("inspection_remarks", "Remarks", "અભિપ્રાય"),
        _col("serial", "Point No.", "મુદ્દા નં.", "number"),
        _col("point", "Point", "મુદ્દો"),
        _col("status", "Status", "સ્થિતિ"),
        _col("action_taken", "Action taken", "કરેલ કાર્યવાહી"),
        _col("compliance_date", "Compliance date", "પૂર્તતા તારીખ", "date"),
    ]
    content = render_xlsx(
        cols,
        rows,
        title=_title(school, lang, "Inspection register", "નિરીક્ષણ રજીસ્ટર"),
        lang=lang,
        sheet_name="Inspections",
    )
    return _xlsx(ctx, content, "inspection-register.xlsx", "inspection", {"register": "inspection", "rows": len(rows)})


@router.get("/inspections/{inspection_id}")
def get_inspection(inspection_id: uuid.UUID, ctx: WorkspaceContext = Depends(workspace_context)):
    i = ctx.records.get("inspection", inspection_id)
    points = _points(ctx, [i.id])
    return {
        "inspection": _inspection_view(ctx, i, points),
        "points": [ctx.records.to_dict("inspection_point", p) for p in points],
    }


@router.patch("/inspections/{inspection_id}")
def update_inspection(
    inspection_id: uuid.UUID, body: InspectionPatch, ctx: WorkspaceContext = Depends(workspace_context)
):
    fields = body.model_dump(mode="json", exclude_unset=True)
    expected = fields.pop("expected_version", None)
    i = ctx.records.update("inspection", inspection_id, fields, expected_version=expected)
    ctx.commit()
    return _inspection_view(ctx, i, _points(ctx, [i.id]))


@router.post("/inspections/{inspection_id}/points", status_code=201)
def add_point(inspection_id: uuid.UUID, body: PointIn, ctx: WorkspaceContext = Depends(workspace_context)):
    i = ctx.records.get("inspection", inspection_id)
    existing = _points(ctx, [i.id])
    p = _add_point(ctx, i, body.point, max((x.serial for x in existing), default=0) + 1)
    ctx.commit()
    return ctx.records.to_dict("inspection_point", p)


@router.patch("/inspection-points/{point_id}")
def update_point(point_id: uuid.UUID, body: PointPatch, ctx: WorkspaceContext = Depends(workspace_context)):
    svc = ctx.records
    p = svc.get("inspection_point", point_id)
    fields = body.model_dump(mode="json", exclude_unset=True)
    expected = fields.pop("expected_version", None)
    status = fields.get("status", p.status)
    action = fields.get("action_taken", p.action_taken)
    if status == "complied":
        if not (action or "").strip():
            raise ServiceError("Record the action taken before marking the point complied", code="invalid_value")
        if not fields.get("compliance_date") and not p.compliance_date:
            fields["compliance_date"] = dt.date.today().isoformat()
    p = svc.update("inspection_point", p.id, fields, expected_version=expected)
    if "status" in fields:
        svc.audit("inspection.point.status", "inspection_point", p.id, {"status": p.status})
    ctx.commit()
    return svc.to_dict("inspection_point", p)
