"""Printable GST invoice / credit note (HTML → PDF with the embedded Gujarati font).

Printed only from the stored invoice row, which never changes once issued.
"""

from __future__ import annotations

from app.documents.pdf_renderer import html_to_pdf, render_html

INVOICE_HTML = """
<style>
 .head td { border: none; vertical-align: top; }
 .r { text-align: right; } .c { text-align: center; } h1 { font-size: 15pt; margin: 0 0 6px; text-align: center; }
 .muted { color: #555; font-size: 9pt; } .tot td { font-weight: 700; }
 .stamp { border: 2px solid #b00; color: #b00; padding: 2px 8px; display: inline-block; font-weight: 700; }
</style>
<h1>{% if inv.doc_type == 'credit_note' %}ક્રેડિટ નોટ / Credit Note{% else %}ટેક્સ ઇન્વૉઇસ / Tax Invoice{% endif %}</h1>
{% if inv.status == 'cancelled' %}
<p class="c"><span class="stamp">CANCELLED / રદ — see credit note</span></p>
{% endif %}
<table class="head"><tr>
 <td style="width:55%">
  <b>{{ inv.seller.name }}</b><br>
  {% if inv.seller.address %}{{ inv.seller.address }}<br>{% endif %}
  GSTIN: {{ inv.seller.gstin or 'Not registered' }}<br>
  State: {{ inv.seller.state_name }} ({{ inv.seller.state_code }})
 </td>
 <td>
  No. / ક્રમાંક: <b>{{ inv.number }}</b><br>
  Date / તારીખ: {{ inv.issue_date | date }}<br>
  {% if original %}Against invoice: {{ original.number }} dated {{ original.issue_date | date }}<br>{% endif %}
  Place of supply: {{ inv.buyer.state_name }} ({{ inv.place_of_supply }})
 </td>
</tr></table>
<p><b>Bill to / ખરીદનાર:</b> {{ inv.buyer.name }}<br>
{% if inv.buyer.address %}{{ inv.buyer.address }}<br>{% endif %}
GSTIN: {{ inv.buyer.gstin or 'Unregistered' }} · State: {{ inv.buyer.state_name }} ({{ inv.buyer.state_code }})</p>
<table>
 <tr><th>#</th><th>Description / વિગત</th><th>SAC</th><th class="r">Amount (₹)</th></tr>
 {% for line in inv.lines %}
 <tr><td class="c">{{ loop.index }}</td><td>{{ line.description }}</td><td>{{ line.sac }}</td>
     <td class="r">{{ line.amount | money }}</td></tr>
 {% endfor %}
 <tr><td colspan="3" class="r">Taxable value / કરપાત્ર મૂલ્ય</td><td class="r">{{ inv.taxable_value | money }}</td></tr>
 {% if inv.igst_rate != '0.00' %}
 <tr><td colspan="3" class="r">IGST @ {{ inv.igst_rate }}%</td><td class="r">{{ inv.igst | money }}</td></tr>
 {% else %}
 <tr><td colspan="3" class="r">CGST @ {{ inv.cgst_rate }}%</td><td class="r">{{ inv.cgst | money }}</td></tr>
 <tr><td colspan="3" class="r">SGST @ {{ inv.sgst_rate }}%</td><td class="r">{{ inv.sgst | money }}</td></tr>
 {% endif %}
 <tr class="tot"><td colspan="3" class="r">Total / કુલ</td><td class="r">{{ inv.total | money }}</td></tr>
</table>
<p>Amount in words: <b>{{ inv.amount_in_words }}</b><br>અંકે અક્ષરે: <b>{{ inv.amount_in_words_gu }}</b></p>
<p class="muted">Plan: {{ inv.plan_name }} ({{ inv.billing_cycle }}){% if inv.period_start %},
 period {{ inv.period_start | date }} – {{ inv.period_end | date }}{% endif %}.
 Tax rules: {{ inv.tax_rule.key }} v{{ inv.tax_rule.version }} ({{ inv.tax_rule.status }}).
 {% if inv.tax_rule.status != 'approved' %}DRAFT rates — VERIFY before use as a statutory invoice.{% endif %}
 This is a computer-generated document.</p>
"""


def invoice_html(view: dict, original: dict | None = None) -> str:
    return render_html(INVOICE_HTML, {"inv": view, "original": original})


def invoice_pdf(view: dict, original: dict | None = None) -> bytes:
    return html_to_pdf(invoice_html(view, original))
