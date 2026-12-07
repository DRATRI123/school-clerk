"""Fill DOCX templates prepared in Microsoft Word.

Placeholders::

    {{employee.name_gu}}              value
    {{employee.basic_pay | money}}    1,23,456.00   (filters: date money amount words upper gu_digits)
    {{deductions[].amount | money}}   in a table row → the row repeats once per item

Word often splits typed text into several runs; placeholders spanning runs
are handled. Runs containing Gujarati get the configured complex-script font
so Gujarati renders correctly in Word and LibreOffice.
"""

from __future__ import annotations

import copy
import io
import re
from dataclasses import dataclass, field

from docx import Document
from docx.oxml.ns import qn
from docx.table import _Row

from .formatting import apply_filter, display, resolve

PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][\w.\[\]]*)\s*(?:\|\s*([a-z_]+)\s*)?\}\}")
ROW_COLLECTION = re.compile(r"\{\{\s*([A-Za-z_][\w.]*)\[\]\.")
GUJARATI = re.compile(r"[઀-૿]")

DEFAULT_GUJARATI_FONT = "Nirmala UI"  # ships with Windows; LibreOffice falls back to Lohit/Noto


@dataclass
class RenderReport:
    missing: list[str] = field(default_factory=list)
    used: list[str] = field(default_factory=list)


def _substitute(text: str, ctx: dict, report: RenderReport, row_ctx: tuple[str, dict] | None) -> str:
    def repl(m: re.Match) -> str:
        path, flt = m.group(1), m.group(2)
        if row_ctx and path.startswith(row_ctx[0] + "[]."):
            found, value = resolve(row_ctx[1], path[len(row_ctx[0]) + 3 :])
        else:
            found, value = resolve(ctx, path)
        if not found:
            if path not in report.missing:
                report.missing.append(path)
            return ""
        if path not in report.used:
            report.used.append(path)
        return apply_filter(value, flt) if flt else display(value)

    return PLACEHOLDER.sub(repl, text)


def _set_gujarati_font(run, font_name: str) -> None:
    rpr = run._element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.insert(0, fonts)
    fonts.set(qn("w:cs"), font_name)
    fonts.set(qn("w:hAnsi"), fonts.get(qn("w:hAnsi")) or font_name)
    lang = rpr.find(qn("w:lang"))
    if lang is None:
        lang = rpr.makeelement(qn("w:lang"), {})
        rpr.append(lang)
    lang.set(qn("w:bidi"), "gu-IN")


def _paragraph(p, ctx, report, row_ctx, font):
    if "{{" not in p.text:
        return
    # 1) placeholders entirely inside one run keep that run's formatting
    for run in p.runs:
        if "{{" in run.text and "}}" in run.text:
            run.text = _substitute(run.text, ctx, report, row_ctx)
    # 2) placeholders split across runs: merge into the first run
    if "{{" in p.text and p.runs:
        full = _substitute(p.text, ctx, report, row_ctx)
        p.runs[0].text = full
        for run in p.runs[1:]:
            run.text = ""
    for run in p.runs:
        if GUJARATI.search(run.text):
            _set_gujarati_font(run, font)


def _cells_paragraphs(row):
    for cell in row.cells:
        yield from cell.paragraphs
        for t in cell.tables:
            for r in t.rows:
                yield from _cells_paragraphs(r)


def _tables(container, ctx, report, font):
    for table in container.tables:
        for row in list(table.rows):
            text = "".join(c.text for c in row.cells)
            m = ROW_COLLECTION.search(text)
            if not m:
                for p in _cells_paragraphs(row):
                    _paragraph(p, ctx, report, None, font)
                continue
            name = m.group(1)
            found, items = resolve(ctx, name)
            if not found and name not in report.missing:
                report.missing.append(name)
            items = items if isinstance(items, list) else []
            anchor = row._tr
            for i, item in enumerate(items):
                new_tr = copy.deepcopy(row._tr)
                anchor.addnext(new_tr)
                anchor = new_tr
                new_row = _Row(new_tr, table)
                item_ctx = {**item, "index": i + 1} if isinstance(item, dict) else {"value": item, "index": i + 1}
                for p in _cells_paragraphs(new_row):
                    _paragraph(p, ctx, report, (name, item_ctx), font)
            row._tr.getparent().remove(row._tr)


def render_docx(
    template: bytes, context: dict, *, gujarati_font: str = DEFAULT_GUJARATI_FONT
) -> tuple[bytes, RenderReport]:
    doc = Document(io.BytesIO(template))
    report = RenderReport()
    parts = [doc]
    for section in doc.sections:
        for hf in (section.header, section.footer, section.first_page_header, section.first_page_footer):
            if not hf.is_linked_to_previous:  # reading an undefined header would create one
                parts.append(hf)
    for part in parts:
        _tables(part, context, report, gujarati_font)
        for p in part.paragraphs:
            _paragraph(p, context, report, None, gujarati_font)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue(), report


def template_placeholders(template: bytes) -> list[str]:
    """All placeholder paths in a template (for mapping verification in the designer)."""
    doc = Document(io.BytesIO(template))
    texts = [p.text for p in doc.paragraphs]
    for t in doc.tables:
        for r in t.rows:
            texts += [c.text for c in r.cells]
    for section in doc.sections:
        for part in (section.header, section.footer):
            if not part.is_linked_to_previous:
                texts += [p.text for p in part.paragraphs]
    found = []
    for text in texts:
        for m in PLACEHOLDER.finditer(text):
            if m.group(1) not in found:
                found.append(m.group(1))
    return found
