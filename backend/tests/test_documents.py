import io
from decimal import Decimal

import pytest
from docx import Document
from docx.oxml.ns import qn
from openpyxl import load_workbook

from app.documents.docx_renderer import render_docx, template_placeholders
from app.documents.formatting import number_in_words, rupees_in_words
from app.documents.pdf_renderer import chromium_path, render_html, render_pdf
from app.documents.xlsx_renderer import render_xlsx


def make_template() -> bytes:
    doc = Document()
    p = doc.add_paragraph()
    # Word frequently splits a placeholder across runs
    p.add_run("નામ: {{employee.")
    p.add_run("name_gu}}").bold = True
    doc.add_paragraph("Basic: {{employee.basic_pay | money}} ({{employee.basic_pay | words}})")
    doc.add_paragraph("DOB: {{employee.date_of_birth | date}} Missing: {{employee.nope}}")
    t = doc.add_table(rows=2, cols=3)
    t.rows[0].cells[0].text = "ક્રમ"
    t.rows[1].cells[0].text = "{{deductions[].index}}"
    t.rows[1].cells[1].text = "{{deductions[].name}}"
    t.rows[1].cells[2].text = "{{deductions[].amount | money}}"
    doc.sections[0].footer.paragraphs[0].text = "{{school.name_en}}"
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


CTX = {
    "employee": {"name_gu": "રમેશભાઈ પટેલ", "basic_pay": "145000.5", "date_of_birth": "1975-05-20"},
    "school": {"name_en": "Shree Vidyalaya"},
    "deductions": [{"name": "GPF", "amount": "3000"}, {"name": "વ્યવસાય વેરો", "amount": "200"}],
}


def test_docx_rendering():
    tpl = make_template()
    assert "employee.name_gu" in template_placeholders(tpl)
    out, report = render_docx(tpl, CTX)
    doc = Document(io.BytesIO(out))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "નામ: રમેશભાઈ પટેલ" in text
    assert "Basic: 1,45,000.50 (Rupees One Lakh Forty-Five Thousand and Fifty Paise Only)" in text
    assert "DOB: 20/05/1975" in text
    assert report.missing == ["employee.nope"]
    rows = [[c.text for c in r.cells] for r in doc.tables[0].rows]
    assert rows == [["ક્રમ", "", ""], ["1", "GPF", "3,000.00"], ["2", "વ્યવસાય વેરો", "200.00"]]
    assert doc.sections[0].footer.paragraphs[0].text == "Shree Vidyalaya"
    run = doc.paragraphs[0].runs[0]
    assert run._element.rPr.find(qn("w:rFonts")).get(qn("w:cs")) == "Nirmala UI"


def test_number_words_indian_system():
    assert number_in_words(1234567) == "Twelve Lakh Thirty-Four Thousand Five Hundred Sixty-Seven"
    assert number_in_words(10_00_00_000) == "Ten Crore"
    assert rupees_in_words(Decimal("45000")) == "Rupees Forty-Five Thousand Only"


def test_xlsx_export():
    cols = [
        {"key": "name_gu", "label_en": "Name", "label_gu": "નામ"},
        {"key": "basic_pay", "label_en": "Basic", "label_gu": "મૂળ પગાર", "type": "currency"},
        {"key": "date_of_birth", "label_en": "DOB", "type": "date"},
    ]
    rows = [
        {"name_gu": "રમેશ", "basic_pay": "45000.10", "date_of_birth": "1975-05-20"},
        {"name_gu": "સુરેશ", "basic_pay": "30000", "date_of_birth": "1980-01-01"},
    ]
    wb = load_workbook(io.BytesIO(render_xlsx(cols, rows, title="પગાર પત્રક", totals=["basic_pay"])))
    ws = wb.active
    assert ws["A1"].value == "પગાર પત્રક" and ws["B3"].value == "મૂળ પગાર"
    assert ws["B4"].value == pytest.approx(45000.10) and ws["C4"].number_format == "DD/MM/YYYY"
    assert ws["B6"].value == "=SUM(B4:B5)"


def test_html_template_is_sandboxed_and_escaped():
    html = render_html(
        "<p>{{ employee.name_gu }}</p><p>{{ x }}</p>",
        {"employee": {"name_gu": "રમેશ"}, "x": "<script>alert(1)</script>"},
    )
    assert "રમેશ" in html and "&lt;script&gt;" in html and "Noto Sans Gujarati" in html
    from jinja2.exceptions import SecurityError, UndefinedError

    with pytest.raises((SecurityError, UndefinedError)):
        render_html("{{ ''.__class__.__mro__ }}", {})


@pytest.mark.skipif(chromium_path() is None, reason="Chromium not installed")
def test_pdf_with_gujarati():
    pytest.importorskip("playwright")
    pdf = render_pdf(
        "<h1>{{ school }}</h1><p>{{ amount | money }} — {{ amount | words }}</p>",
        {"school": "શ્રી વિદ્યાલય, ક્ષેત્ર", "amount": "125000"},
        page={"size": "A4"},
    )
    assert pdf.startswith(b"%PDF") and len(pdf) > 5000
    assert b"NotoSansGujarati" in pdf  # font embedded in the PDF


def test_document_api_generate_snapshot_and_export(owner):
    emp = owner.post(
        "/api/v1/data/employees",
        json={
            "fields": {
                "name_en": "Ramesh",
                "name_gu": "રમેશભાઈ પટેલ",
                "basic_pay": "145000.50",
                "date_of_birth": "1975-05-20",
                "aadhaar": "123412341234",
            }
        },
    ).json()
    r = owner.post(
        "/api/v1/documents/templates/docx",
        data={"name_en": "Pay certificate"},
        files={"file": ("t.docx", make_template(), "application/octet-stream")},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    known = {p["path"]: p["known"] for p in body["placeholders"]}
    assert known["employee.name_gu"] is True and known["employee.nope"] is False
    r = owner.post(
        "/api/v1/documents/generate",
        json={"template_id": body["template"]["id"], "employee_id": emp["id"], "document_number": "LPC/2026/001"},
    )
    assert r.status_code == 201, r.text
    gen = r.json()
    assert "employee.nope" in gen["missing_fields"]
    dl = owner.get(gen["download_url"])
    assert dl.status_code == 200 and dl.headers["cache-control"] == "no-store"
    assert "રમેશભાઈ પટેલ" in "\n".join(p.text for p in Document(io.BytesIO(dl.content)).paragraphs)
    # changing the master later does not change the issued snapshot
    owner.patch(f"/api/v1/data/employees/{emp['id']}", json={"fields": {"name_gu": "બદલાયેલ નામ"}})
    again = owner.get(gen["download_url"]).content
    assert again == dl.content
    x = owner.post(
        "/api/v1/documents/export/xlsx",
        json={"entity": "employee", "columns": ["name_gu", "basic_pay"], "totals": ["basic_pay"]},
    )
    assert x.status_code == 200
    ws = load_workbook(io.BytesIO(x.content)).active
    assert ws["A1"].value == "નામ (ગુજરાતી)" and ws["A2"].value == "બદલાયેલ નામ"
