// Employee master field layout (keys match the backend model / mapping catalogue).

export type EmpField = {
  key: string;
  en: string;
  gu: string;
  type?: "text" | "date" | "number" | "textarea" | "select";
  options?: { value: string; en: string; gu: string }[];
  perm?: string; // permission needed to edit
  sensitive?: boolean;
};

export const EMPLOYEE_SECTIONS: { id: string; titleKey: "personal" | "employment" | "financial" | "sensitive"; fields: EmpField[] }[] = [
  {
    id: "personal",
    titleKey: "personal",
    fields: [
      { key: "employee_code", en: "Employee ID", gu: "કર્મચારી નંબર" },
      { key: "name_gu", en: "Name (Gujarati)", gu: "નામ (ગુજરાતી)" },
      { key: "name_en", en: "Name (English)", gu: "નામ (અંગ્રેજી)" },
      { key: "father_name", en: "Father's name", gu: "પિતાનું નામ" },
      { key: "mother_name", en: "Mother's name", gu: "માતાનું નામ" },
      { key: "date_of_birth", en: "Date of birth", gu: "જન્મ તારીખ", type: "date" },
      {
        key: "gender",
        en: "Gender",
        gu: "જાતિ",
        type: "select",
        options: [
          { value: "female", en: "Female", gu: "સ્ત્રી" },
          { value: "male", en: "Male", gu: "પુરુષ" },
          { value: "other", en: "Other", gu: "અન્ય" },
        ],
      },
      { key: "mobile", en: "Mobile", gu: "મોબાઇલ" },
      { key: "email", en: "Email", gu: "ઇમેઇલ" },
      { key: "address", en: "Address", gu: "સરનામું", type: "textarea" },
    ],
  },
  {
    id: "employment",
    titleKey: "employment",
    fields: [
      { key: "designation", en: "Designation", gu: "હોદ્દો" },
      { key: "subject", en: "Subject", gu: "વિષય" },
      { key: "department", en: "Department", gu: "વિભાગ" },
      {
        key: "employment_type",
        en: "Employment type",
        gu: "નોકરીનો પ્રકાર",
        type: "select",
        options: [
          { value: "permanent", en: "Permanent", gu: "કાયમી" },
          { value: "probation", en: "Probation", gu: "અજમાયશી" },
          { value: "fixed_pay", en: "Fixed pay (Vidyasahayak)", gu: "ફિક્સ પગાર (વિદ્યાસહાયક)" },
          { value: "contract", en: "Contract", gu: "કરાર આધારિત" },
        ],
      },
      { key: "appointment_date", en: "Appointment date", gu: "નિમણૂક તારીખ", type: "date" },
      { key: "joining_date", en: "Joining date", gu: "હાજર તારીખ", type: "date" },
      { key: "appointment_order_number", en: "Appointment order no.", gu: "નિમણૂક હુકમ નંબર" },
      { key: "confirmation_date", en: "Confirmation date", gu: "કાયમી તારીખ", type: "date" },
      { key: "seniority_number", en: "Seniority number", gu: "સિનિયોરિટી ક્રમ", type: "number" },
      { key: "retirement_date", en: "Retirement date", gu: "નિવૃત્તિ તારીખ", type: "date" },
    ],
  },
  {
    id: "financial",
    titleKey: "financial",
    fields: [
      { key: "basic_pay", en: "Basic pay (₹)", gu: "મૂળ પગાર (₹)", type: "number", perm: "employee.financial.write" },
      { key: "pay_level", en: "Pay level", gu: "પે લેવલ", perm: "employee.financial.write" },
      { key: "grade_pay", en: "Grade pay (₹)", gu: "ગ્રેડ પે (₹)", type: "number", perm: "employee.financial.write" },
      {
        key: "pension_scheme",
        en: "Pension scheme",
        gu: "પેન્શન યોજના",
        type: "select",
        perm: "employee.financial.write",
        options: [
          { value: "OPS", en: "Old pension (GPF)", gu: "જૂની પેન્શન (જી.પી.એફ.)" },
          { value: "NPS", en: "NPS", gu: "એન.પી.એસ." },
        ],
      },
      { key: "gpf_number", en: "GPF number", gu: "જી.પી.એફ. નંબર", perm: "employee.financial.write" },
      { key: "pran", en: "PRAN", gu: "પ્રાન નંબર", perm: "employee.financial.write" },
      { key: "bank_name", en: "Bank", gu: "બેંક" },
      { key: "bank_ifsc", en: "IFSC", gu: "IFSC કોડ" },
    ],
  },
  {
    id: "sensitive",
    titleKey: "sensitive",
    fields: [
      { key: "aadhaar", en: "Aadhaar", gu: "આધાર નંબર", sensitive: true, perm: "employee.sensitive.write" },
      { key: "pan", en: "PAN", gu: "પાન નંબર", sensitive: true, perm: "employee.sensitive.write" },
      {
        key: "bank_account_number",
        en: "Bank account no.",
        gu: "બેંક ખાતા નંબર",
        sensitive: true,
        perm: "employee.sensitive.write",
      },
    ],
  },
];

export const ALL_EMPLOYEE_FIELDS = EMPLOYEE_SECTIONS.flatMap((s) => s.fields);

export const SERVICE_EVENT_TYPES: { value: string; en: string; gu: string }[] = [
  { value: "appointment", en: "Appointment", gu: "નિમણૂક" },
  { value: "joining", en: "Joining", gu: "હાજર" },
  { value: "confirmation", en: "Confirmation", gu: "કાયમી" },
  { value: "promotion", en: "Promotion", gu: "બઢતી" },
  { value: "increment", en: "Increment", gu: "ઇજાફો" },
  { value: "transfer", en: "Transfer", gu: "બદલી" },
  { value: "pay_fixation", en: "Pay fixation", gu: "પગાર બાંધણી" },
  { value: "leave", en: "Leave", gu: "રજા" },
  { value: "training", en: "Training", gu: "તાલીમ" },
  { value: "qualification", en: "Qualification", gu: "લાયકાત" },
  { value: "suspension", en: "Suspension", gu: "ફરજ મોકૂફી" },
  { value: "reinstatement", en: "Reinstatement", gu: "પુનઃસ્થાપન" },
  { value: "service_verification", en: "Service verification", gu: "સેવા ચકાસણી" },
  { value: "retirement", en: "Retirement", gu: "નિવૃત્તિ" },
];

/** ISO yyyy-mm-dd → dd/mm/yyyy */
export function fmtDate(v?: string | null): string {
  if (!v) return "";
  const [y, m, d] = v.slice(0, 10).split("-");
  return d && m && y ? `${d}/${m}/${y}` : v;
}

export function fmtMoney(v?: string | number | null): string {
  if (v === null || v === undefined || v === "") return "";
  const n = Number(v);
  return Number.isFinite(n) ? n.toLocaleString("en-IN", { minimumFractionDigits: 0, maximumFractionDigits: 2 }) : String(v);
}
