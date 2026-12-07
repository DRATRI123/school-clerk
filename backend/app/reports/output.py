"""Report result → XLSX (existing renderer) and printable HTML/PDF (existing renderer)."""

from __future__ import annotations

from app.documents.formatting import apply_filter, as_decimal
from app.documents.pdf_renderer import render_html
from app.documents.xlsx_renderer import render_xlsx

SUBTOTAL = {"gu": "પેટા કુલ", "en": "Subtotal"}
GRAND_TOTAL = {"gu": "કુલ સરવાળો", "en": "Grand total"}


def _label(col: dict, lang: str) -> str:
    return (col.get("label_gu") if lang == "gu" else None) or col.get("label_en") or col["key"]


def table_layout(result: dict, lang: str = "gu") -> tuple[list[dict], list[dict]]:
    """Flatten a result into export columns and rows: detail rows, a subtotal row after
    each group and a grand-total row. Each row carries ``_kind`` (detail/subtotal/total)."""
    groups = result["group_columns"]
    details = result["columns"]
    aggs = result["aggregate_columns"]
    cols = [*groups, *details, *aggs]
    rows: list[dict] = []
    first = cols[0]["key"] if cols else None
    if groups:
        for g in result["groups"]:
            for r in g["rows"]:
                rows.append({**g["key"], **r, "_kind": "detail"})
            sub = {**g["key"], **g["aggregates"], "_kind": "subtotal"}
            if details and g["rows"]:
                # label the subtotal under the first detail column (group values stay in their columns)
                sub[details[0]["key"]] = f"{SUBTOTAL[lang]} ({g['count']})"
            rows.append(sub)
    else:
        rows = [{**r, "_kind": "detail"} for r in result["rows"]]
    if result.get("grand_total"):
        total = {**result["grand_total"], "_kind": "total"}
        label_col = next((c["key"] for c in cols if c["key"] not in result["grand_total"]), first)
        if label_col is not None:
            total[label_col] = f"{GRAND_TOTAL[lang]} ({result['total_rows']})"
        rows.append(total)
    return cols, rows


def to_xlsx(result: dict, *, title: str | None, lang: str = "gu") -> bytes:
    cols, rows = table_layout(result, lang)
    return render_xlsx(
        [{"key": c["key"], "label_en": c["label_en"], "label_gu": c["label_gu"], "type": c["type"]} for c in cols],
        rows,
        title=title,
        lang=lang,
        sheet_name="Report",
    )


def _fmt(value, typ: str) -> str:
    if value is None:
        return ""
    try:
        if typ in ("currency", "decimal"):
            return apply_filter(value, "money")
        if typ == "number":
            return apply_filter(value, "amount")
        if typ == "date":
            return apply_filter(value, "date")
    except (ArithmeticError, ValueError):
        pass
    return str(value)


TEMPLATE = """
<h2 style="margin:0 0 4px 0">{{ title }}</h2>
<div style="font-size:9pt;color:#555;margin-bottom:8px">{{ subtitle }}</div>
<table>
  <thead><tr>{% for h in headers %}<th style="background:#1f4e79;color:#fff">{{ h }}</th>{% endfor %}</tr></thead>
  <tbody>
  {% for row in rows %}
    <tr style="{{ row.style }}">{% for cell in row.cells %}
      <td style="text-align:{{ cell.align }}">{{ cell.text }}</td>{% endfor %}</tr>
  {% endfor %}
  </tbody>
</table>
"""


def to_html(result: dict, *, title: str, lang: str = "gu") -> str:
    cols, rows = table_layout(result, lang)
    styles = {
        "detail": "",
        "subtotal": "font-weight:700;background:#eef3f8",
        "total": "font-weight:700;background:#dde7f0",
    }
    body_rows = []
    for r in rows:
        cells = []
        for c in cols:
            v = r.get(c["key"])
            numeric = c["type"] in ("currency", "decimal", "number") and as_decimal(v) is not None
            text = _fmt(v, c["type"]) if numeric or c["type"] == "date" else ("" if v is None else str(v))
            cells.append({"text": text, "align": "right" if numeric else "left"})
        body_rows.append({"style": styles[r["_kind"]], "cells": cells})
    subtitle = (
        f"{result['entity_label_gu'] if lang == 'gu' else result['entity_label_en']} · "
        f"{'નોંધો' if lang == 'gu' else 'Records'}: {result['total_rows']} · {result['as_of']}"
    )
    context = {"title": title, "subtitle": subtitle, "headers": [_label(c, lang) for c in cols], "rows": body_rows}
    page = {"size": "A4", "orientation": "landscape" if len(cols) > 6 else "portrait", "margin_mm": 10}
    return render_html(TEMPLATE, context, page=page)
