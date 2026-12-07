"""Built-in certificate layouts (HTML → PDF with the embedded Gujarati font) and their data context.

A certificate is printed from its frozen ``snapshot`` only, so a reprint months later shows
exactly what was issued, whatever has changed in the student master since.
"""

from __future__ import annotations

import datetime as dt
import re

from app.core import crypto

from .words import date_in_words

KINDS = ("lc", "bonafide", "character")
KIND_PREFIX = {"lc": "LC", "bonafide": "BC", "character": "CC"}
TITLES = {
    "lc": ("શાળા છોડ્યાનું પ્રમાણપત્ર", "School Leaving Certificate"),
    "bonafide": ("બોનાફાઇડ (અભ્યાસ) પ્રમાણપત્ર", "Bonafide Certificate"),
    "character": ("ચારિત્ર્ય પ્રમાણપત્ર", "Character Certificate"),
}


def gr_sort_key(gr: str | None) -> tuple:
    """Natural order: 2 < 10 < 10A < 11."""
    parts = re.split(r"(\d+)", gr or "")
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p.lower()) for p in parts if p)


def academic_year_for(d: dt.date, start_month: int = 6) -> str:
    """Fallback label when the school has no academic-year master row covering the date."""
    first = d.year if d.month >= start_month else d.year - 1
    return f"{first}-{str(first + 1)[-2:]}"


def certificate_number(kind: str, year: str, serial: int) -> str:
    return f"{KIND_PREFIX[kind]}/{year}/{serial:04d}"


def words(d: str | dt.date | None) -> dict:
    if isinstance(d, str):
        d = dt.date.fromisoformat(d[:10])
    return {"en": date_in_words(d, "en"), "gu": date_in_words(d, "gu")}


def template_context(cert: dict, *, reveal_sensitive: bool) -> dict:
    """Context for built-in layouts and for Word templates: {{student.*}}, {{school.*}},
    {{certificate.*}}. Values come from the frozen snapshot."""
    snap = cert.get("snapshot") or {}
    student = dict(snap.get("student") or {})
    student["aadhaar_masked"] = None
    if student.get("aadhaar"):
        plain = crypto.decrypt(student["aadhaar"])
        student["aadhaar"] = plain if reveal_sensitive else crypto.mask(plain)
        student["aadhaar_masked"] = crypto.mask(plain)
    dob = words(student.get("date_of_birth")) if student.get("date_of_birth") else {"en": "", "gu": ""}
    student["date_of_birth_words_en"] = dob["en"]
    student["date_of_birth_words_gu"] = dob["gu"]
    certificate = {k: v for k, v in cert.items() if k != "snapshot"}
    for f in ("issue_date", "leaving_date"):
        w = words(cert.get(f)) if cert.get(f) else {"en": "", "gu": ""}
        certificate[f + "_words_en"], certificate[f + "_words_gu"] = w["en"], w["gu"]
    title_gu, title_en = TITLES[cert["kind"]]
    certificate["title_gu"], certificate["title_en"] = title_gu, title_en
    return {
        "student": student,
        "school": snap.get("school") or {},
        "certificate": certificate,
        "today": dt.date.today().isoformat(),
    }


_HEADER = """
<div style="text-align:center;border-bottom:2px solid #333;padding-bottom:6px;margin-bottom:10px">
  <div style="font-size:16pt;font-weight:700">{{ school.name_gu or school.name_en }}</div>
  {% if school.name_gu and school.name_en %}<div style="font-size:12pt">{{ school.name_en }}</div>{% endif %}
  <div style="font-size:9pt">{{ school.address or '' }}
    {% if school.udise_code %} · UDISE: {{ school.udise_code }}{% endif %}
    {% if school.index_number %} · ઇન્ડેક્સ નં. / Index No.: {{ school.index_number }}{% endif %}</div>
</div>
{% if certificate.is_duplicate %}
<div style="text-align:center;margin:4px 0 8px"><span style="border:2px solid #b00;color:#b00;
  font-weight:700;padding:2px 14px;letter-spacing:2px">DUPLICATE / દ્વિતીય નકલ</span>
  <div style="font-size:9pt">{{ certificate.duplicate_reason or '' }}</div></div>
{% endif %}
<div style="text-align:center;font-size:14pt;font-weight:700;margin:6px 0">
  {{ certificate.title_gu }} / {{ certificate.title_en }}</div>
<table style="border:none;margin-bottom:8px"><tr>
  <td style="border:none">ક્રમાંક / No.: <b>{{ certificate.certificate_number }}</b></td>
  <td style="border:none;text-align:center">જી.આર. નં. / G.R. No.: <b>{{ student.gr_number }}</b></td>
  <td style="border:none;text-align:right">તારીખ / Date: <b>{{ certificate.issue_date|date }}</b></td>
</tr></table>
"""

_SIGN = """
<table style="border:none;margin-top:48px"><tr>
  <td style="border:none">સ્થળ / Place: {{ school.taluka or school.district or '' }}<br>
    તારીખ / Date: {{ certificate.issue_date|date }}</td>
  <td style="border:none;text-align:center">વર્ગ શિક્ષક<br>Class Teacher</td>
  <td style="border:none;text-align:center">કારકુન<br>Clerk</td>
  <td style="border:none;text-align:right">આચાર્ય<br>Principal<br>{{ school.headmaster_name or '' }}</td>
</tr></table>
"""

LC_HTML = (
    _HEADER
    + """
<table>
{% set rows = [
  ("વિદ્યાર્થીનું પૂરું નામ / Full name", (student.name_gu or '') ~ (' / ' if student.name_gu else '') ~ student.name_en),
  ("પિતાનું નામ / Father's name", student.father_name),
  ("માતાનું નામ / Mother's name", student.mother_name),
  ("અટક / Surname", student.surname),
  ("રાષ્ટ્રીયતા / Nationality", student.nationality),
  ("માતૃભાષા / Mother tongue", student.mother_tongue),
  ("ધર્મ અને જ્ઞાતિ / Religion and caste",
     (student.religion or '') ~ (' — ' if student.caste else '') ~ (student.caste or '')
     ~ (' (' ~ student.caste_category ~ ')' if student.caste_category else '')),
  ("જન્મ સ્થળ / Place of birth", student.birth_place),
  ("જન્મ તારીખ (અંકમાં) / Date of birth (figures)", student.date_of_birth|date if student.date_of_birth else ''),
  ("જન્મ તારીખ (શબ્દોમાં) / Date of birth (words)",
     student.date_of_birth_words_gu ~ ' / ' ~ student.date_of_birth_words_en if student.date_of_birth else ''),
  ("આધાર નં. / Aadhaar No.", student.aadhaar_masked),
  ("યુ-ડાયસ વિદ્યાર્થી નં. / UDISE student ID (PEN)", student.udise_student_id),
  ("અગાઉની શાળા / Previous school", student.previous_school),
  ("પ્રવેશ તારીખ અને ધોરણ / Date and standard of admission",
     (student.admission_date|date if student.admission_date else '') ~ (' — ધો. / Std. ' ~ student.admission_standard
     if student.admission_standard else '')),
  ("અભ્યાસમાં પ્રગતિ / Progress", certificate.progress),
  ("વર્તણૂક / Conduct", certificate.conduct),
  ("શાળા છોડ્યાની તારીખ / Date of leaving",
     (certificate.leaving_date|date if certificate.leaving_date else '')
     ~ (' (' ~ certificate.leaving_date_words_gu ~ ')' if certificate.leaving_date else '')),
  ("કયા ધોરણમાં અભ્યાસ કરતા હતા / Standard studying in", certificate.standard_studying),
  ("શાળા છોડવાનું કારણ / Reason for leaving", certificate.leaving_reason),
  ("શેરો / Remarks", certificate.remarks),
] %}
{% for label, value in rows %}
<tr><td style="width:42%">{{ loop.index }}. {{ label }}</td><td>{{ value or '—' }}</td></tr>
{% endfor %}
</table>
<p style="font-size:10pt;margin-top:10px">ઉપરની માહિતી શાળાના જનરલ રજીસ્ટર મુજબ છે. /
Certified that the above information is in accordance with the school General Register.</p>
"""
    + _SIGN
)

BONAFIDE_HTML = (
    _HEADER
    + """
<p style="line-height:2">આથી પ્રમાણિત કરવામાં આવે છે કે <b>{{ student.name_gu or student.name_en }}</b>
(જી.આર. નં. {{ student.gr_number }}) આ શાળામાં ધોરણ <b>{{ certificate.standard_studying or '' }}</b> માં
વર્ષ {{ certificate.academic_year }} દરમિયાન નિયમિત વિદ્યાર્થી તરીકે અભ્યાસ કરે છે. શાળાના જનરલ રજીસ્ટર મુજબ
{% if student.date_of_birth %}તેની જન્મ તારીખ {{ student.date_of_birth|date }}
({{ student.date_of_birth_words_gu }}) છે.{% endif %}</p>
<p style="line-height:2">This is to certify that <b>{{ student.name_en }}</b> (G.R. No. {{ student.gr_number }})
is a bonafide student of this school studying in Standard <b>{{ certificate.standard_studying or '' }}</b>
in the academic year {{ certificate.academic_year }}.
{% if student.date_of_birth %}According to the General Register, the date of birth is
{{ student.date_of_birth|date }} ({{ student.date_of_birth_words_en }}).{% endif %}</p>
{% if certificate.purpose %}<p>હેતુ / Purpose: {{ certificate.purpose }}</p>{% endif %}
"""
    + _SIGN
)

CHARACTER_HTML = (
    _HEADER
    + """
<p style="line-height:2">આથી પ્રમાણિત કરવામાં આવે છે કે <b>{{ student.name_gu or student.name_en }}</b>
(જી.આર. નં. {{ student.gr_number }}) આ શાળાના વિદ્યાર્થી
{% if student.admission_date %}તા. {{ student.admission_date|date }} થી{% endif %}
{% if certificate.leaving_date %} તા. {{ certificate.leaving_date|date }} સુધી{% endif %} હતા/છે.
મારી જાણ મુજબ તેમની વર્તણૂક <b>{{ certificate.conduct or 'સારી' }}</b> છે.</p>
<p style="line-height:2">This is to certify that <b>{{ student.name_en }}</b> (G.R. No. {{ student.gr_number }})
is/was a student of this school
{% if student.admission_date %}from {{ student.admission_date|date }}{% endif %}
{% if certificate.leaving_date %} to {{ certificate.leaving_date|date }}{% endif %}.
To the best of my knowledge, the conduct and character are <b>{{ certificate.conduct or 'Good' }}</b>.</p>
{% if certificate.purpose %}<p>હેતુ / Purpose: {{ certificate.purpose }}</p>{% endif %}
"""
    + _SIGN
)

LAYOUTS = {"lc": LC_HTML, "bonafide": BONAFIDE_HTML, "character": CHARACTER_HTML}
