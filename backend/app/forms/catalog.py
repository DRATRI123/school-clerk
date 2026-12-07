"""Catalogue of master-record fields that forms and documents can map to.

Every master field has a stable unique key (``employee.date_of_birth``), a
type, and Gujarati/English labels. Forms reference these keys instead of
copying employee data, so updating the master updates every live form.
Custom fields defined per tenant are added at runtime as
``employee.custom.<key>``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MasterField:
    key: str
    type: str  # FieldType value
    label_en: str
    label_gu: str
    sensitive: bool = False


def _f(key, type_, en, gu, sensitive=False):
    return MasterField(key, type_, en, gu, sensitive)


EMPLOYEE_FIELDS = [
    _f("employee.employee_code", "text", "Employee ID", "કર્મચારી નંબર"),
    _f("employee.name_en", "text", "Name (English)", "નામ (અંગ્રેજી)"),
    _f("employee.name_gu", "text", "Name (Gujarati)", "નામ (ગુજરાતી)"),
    _f("employee.father_name", "text", "Father's name", "પિતાનું નામ"),
    _f("employee.mother_name", "text", "Mother's name", "માતાનું નામ"),
    _f("employee.date_of_birth", "date", "Date of birth", "જન્મ તારીખ"),
    _f("employee.gender", "dropdown", "Gender", "જાતિ"),
    _f("employee.address", "long_text", "Address", "સરનામું"),
    _f("employee.mobile", "mobile", "Mobile", "મોબાઇલ", True),
    _f("employee.email", "email", "Email", "ઇમેઇલ", True),
    _f("employee.appointment_date", "date", "Appointment date", "નિમણૂક તારીખ"),
    _f("employee.joining_date", "date", "Joining date", "હાજર તારીખ"),
    _f("employee.designation", "text", "Designation", "હોદ્દો"),
    _f("employee.department", "text", "Department", "વિભાગ"),
    _f("employee.subject", "text", "Subject", "વિષય"),
    _f("employee.employment_category", "dropdown", "Employment category", "નોકરીની કેટેગરી"),
    _f("employee.employment_type", "dropdown", "Employment type", "નોકરીનો પ્રકાર"),
    _f("employee.confirmation_date", "date", "Confirmation date", "કાયમી તારીખ"),
    _f("employee.probation_end_date", "date", "Probation end date", "અજમાયશી સમાપ્તિ તારીખ"),
    _f("employee.seniority_number", "number", "Seniority number", "સિનિયોરિટી ક્રમ"),
    _f("employee.retirement_date", "date", "Retirement date", "નિવૃત્તિ તારીખ"),
    _f("employee.basic_pay", "currency", "Basic pay", "મૂળ પગાર"),
    _f("employee.pay_level", "text", "Pay level", "પે લેવલ"),
    _f("employee.grade_pay", "currency", "Grade pay", "ગ્રેડ પે"),
    _f("employee.gpf_number", "text", "GPF number", "જી.પી.એફ. નંબર"),
    _f("employee.pran", "text", "PRAN", "પ્રાન નંબર"),
    _f("employee.pension_scheme", "dropdown", "Pension scheme", "પેન્શન યોજના"),
    _f("employee.pan", "text", "PAN", "પાન નંબર", True),
    _f("employee.aadhaar", "text", "Aadhaar", "આધાર નંબર", True),
    _f("employee.bank_name", "text", "Bank name", "બેંકનું નામ"),
    _f("employee.bank_account_number", "text", "Bank account number", "બેંક ખાતા નંબર", True),
    _f("employee.bank_ifsc", "text", "IFSC", "IFSC કોડ"),
]

SCHOOL_FIELDS = [
    _f("school.name_en", "text", "School name (English)", "શાળાનું નામ (અંગ્રેજી)"),
    _f("school.name_gu", "text", "School name (Gujarati)", "શાળાનું નામ (ગુજરાતી)"),
    _f("school.udise_code", "text", "UDISE code", "યુ-ડાયસ કોડ"),
    _f("school.index_number", "text", "School index number", "શાળા ઇન્ડેક્સ નંબર"),
    _f("school.address", "long_text", "Address", "સરનામું"),
    _f("school.district", "text", "District", "જિલ્લો"),
    _f("school.taluka", "text", "Taluka", "તાલુકો"),
    _f("school.management_name", "text", "Management", "સંચાલક મંડળ"),
    _f("school.headmaster_name", "text", "Headmaster", "આચાર્ય"),
]

CATALOG: dict[str, MasterField] = {f.key: f for f in EMPLOYEE_FIELDS + SCHOOL_FIELDS}

# Types that can safely receive each source type in a mapping.
COMPATIBLE = {
    "number": {"number", "decimal", "currency", "percentage", "text", "formula"},
    "currency": {"number", "decimal", "currency", "text", "formula"},
    "date": {"date", "text", "formula"},
    "text": {"text", "long_text", "dropdown", "formula"},
    "long_text": {"text", "long_text"},
    "dropdown": {"dropdown", "text", "radio"},
    "mobile": {"mobile", "text"},
    "email": {"email", "text"},
}


def catalog_list() -> list[dict]:
    return [f.__dict__ for f in CATALOG.values()]
