"""Excel export with Gujarati/English headers and Indian number formats."""

from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .formatting import as_date, as_decimal

# Excel custom format giving 1,23,45,678.00 grouping
INDIAN_MONEY = "[>=10000000]##\\,##\\,##\\,##0.00;[>=100000]##\\,##\\,##0.00;##,##0.00"
FONT_NAME = "Nirmala UI"
NUMERIC = {"number", "decimal", "currency", "percentage", "formula_number"}


def render_xlsx(
    columns: list[dict],
    rows: list[dict],
    *,
    title: str | None = None,
    lang: str = "gu",
    totals: list[str] | None = None,
    sheet_name: str = "Report",
) -> bytes:
    """columns: [{key, label_en, label_gu, type}] ; rows: list of dicts keyed by column key."""
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name[:31]
    thin = Side(style="thin", color="999999")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    r = 1
    if title:
        ws.cell(row=1, column=1, value=title).font = Font(name=FONT_NAME, bold=True, size=14)
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(1, len(columns)))
        r = 3
    header_row = r
    for c, col in enumerate(columns, start=1):
        label = (col.get("label_gu") if lang == "gu" else None) or col.get("label_en") or col["key"]
        cell = ws.cell(row=r, column=c, value=label)
        cell.font = Font(name=FONT_NAME, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E79")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border
    widths = [len(str(ws.cell(row=header_row, column=c).value or "")) + 2 for c in range(1, len(columns) + 1)]

    for row in rows:
        r += 1
        for c, col in enumerate(columns, start=1):
            v = row.get(col["key"])
            t = col.get("type", "text")
            cell = ws.cell(row=r, column=c)
            if t in NUMERIC and as_decimal(v) is not None:
                cell.value = as_decimal(v)  # Decimal is written exactly, never via float
                cell.number_format = INDIAN_MONEY if t == "currency" else ("0" if t == "number" else "0.00")
            elif t == "date" and as_date(v) is not None:
                cell.value = as_date(v)
                cell.number_format = "DD/MM/YYYY"
            else:
                cell.value = "" if v is None else str(v)
            cell.font = Font(name=FONT_NAME)
            cell.border = border
            widths[c - 1] = max(widths[c - 1], min(len(str(cell.value or "")) + 2, 60))

    if totals and rows:
        r += 1
        ws.cell(row=r, column=1, value="કુલ / Total" if lang == "gu" else "Total").font = Font(name=FONT_NAME, bold=True)
        for c, col in enumerate(columns, start=1):
            if col["key"] in totals:
                letter = get_column_letter(c)
                cell = ws.cell(row=r, column=c, value=f"=SUM({letter}{header_row + 1}:{letter}{r - 1})")
                cell.font = Font(name=FONT_NAME, bold=True)
                cell.number_format = INDIAN_MONEY if col.get("type") == "currency" else "0.00"
                cell.border = border

    for c, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(c)].width = max(10, w)
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    if rows:
        ws.auto_filter.ref = f"A{header_row}:{get_column_letter(len(columns))}{header_row + len(rows)}"
    ws.page_setup.orientation = "landscape" if len(columns) > 6 else "portrait"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.print_title_rows = f"{header_row}:{header_row}"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
