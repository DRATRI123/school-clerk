// School administration (mirrors backend app/api/school_admin.py).

export type Student = {
  id: string;
  version: number;
  school_id: string;
  gr_number: string;
  name_en: string;
  name_gu?: string | null;
  status: "studying" | "left" | "passed";
  date_of_birth?: string | null;
  date_of_birth_words_en?: string;
  date_of_birth_words_gu?: string;
  current_standard?: string | null;
  division?: string | null;
  roll_number?: number | null;
  left_date?: string | null;
  [key: string]: any;
};

export type Certificate = {
  id: string;
  version: number;
  kind: "lc" | "bonafide" | "character";
  certificate_number: string;
  academic_year: string;
  serial_number: number;
  copy_number: number;
  issue_date: string;
  leaving_date?: string | null;
  leaving_reason?: string | null;
  standard_studying?: string | null;
  progress?: string | null;
  conduct?: string | null;
  purpose?: string | null;
  is_duplicate: boolean;
  original_id?: string | null;
  duplicate_reason?: string | null;
  student_id: string;
  student_name_en?: string;
  student_name_gu?: string;
  gr_number?: string;
  notice_en?: string;
  notice_gu?: string;
};

export type StudentField = {
  key: string;
  en: string;
  gu: string;
  type?: "text" | "date" | "number" | "select" | "textarea";
  options?: { value: string; en: string; gu: string }[];
  sensitive?: boolean;
  required?: boolean;
};

export const GENDERS = [
  { value: "male", en: "Male", gu: "પુરુષ" },
  { value: "female", en: "Female", gu: "સ્ત્રી" },
  { value: "other", en: "Other", gu: "અન્ય" },
];
export const STATUSES = [
  { value: "studying", en: "Studying", gu: "અભ્યાસ ચાલુ" },
  { value: "left", en: "Left", gu: "શાળા છોડી" },
  { value: "passed", en: "Passed out", gu: "ઉત્તીર્ણ" },
];
export const CATEGORIES = [
  { value: "GEN", en: "General", gu: "સામાન્ય" },
  { value: "SEBC", en: "SEBC / OBC", gu: "સા.શૈ.પ. / ઓબીસી" },
  { value: "SC", en: "SC", gu: "અનુ. જાતિ" },
  { value: "ST", en: "ST", gu: "અનુ. જનજાતિ" },
  { value: "EWS", en: "EWS", gu: "આ.ન.વ." },
];

export const STUDENT_SECTIONS: { id: string; en: string; gu: string; fields: StudentField[] }[] = [
  {
    id: "gr",
    en: "General Register",
    gu: "જનરલ રજીસ્ટર",
    fields: [
      { key: "gr_number", en: "G.R. No.", gu: "જી.આર. નં.", required: true },
      { key: "admission_date", en: "Admission date", gu: "પ્રવેશ તારીખ", type: "date" },
      { key: "admission_standard", en: "Admitted in standard", gu: "પ્રવેશ ધોરણ" },
      { key: "current_standard", en: "Current standard", gu: "હાલનું ધોરણ" },
      { key: "division", en: "Division", gu: "વર્ગ" },
      { key: "roll_number", en: "Roll no.", gu: "રોલ નં.", type: "number" },
      { key: "previous_school", en: "Previous school", gu: "અગાઉની શાળા" },
      { key: "status", en: "Status", gu: "સ્થિતિ", type: "select", options: STATUSES },
      { key: "left_date", en: "Leaving date", gu: "શાળા છોડ્યા તારીખ", type: "date" },
    ],
  },
  {
    id: "names",
    en: "Name and family",
    gu: "નામ અને કુટુંબ",
    fields: [
      { key: "name_gu", en: "Name (Gujarati)", gu: "નામ (ગુજરાતી)" },
      { key: "name_en", en: "Name (English)", gu: "નામ (અંગ્રેજી)", required: true },
      { key: "surname", en: "Surname", gu: "અટક" },
      { key: "father_name", en: "Father's name", gu: "પિતાનું નામ" },
      { key: "mother_name", en: "Mother's name", gu: "માતાનું નામ" },
      { key: "guardian_name", en: "Guardian", gu: "વાલીનું નામ" },
      { key: "guardian_relation", en: "Guardian's relation", gu: "વાલીનો સંબંધ" },
      { key: "guardian_occupation", en: "Guardian's occupation", gu: "વાલીનો વ્યવસાય" },
      { key: "mobile", en: "Mobile", gu: "મોબાઇલ" },
    ],
  },
  {
    id: "personal",
    en: "Personal details",
    gu: "વ્યક્તિગત વિગતો",
    fields: [
      { key: "date_of_birth", en: "Date of birth", gu: "જન્મ તારીખ", type: "date" },
      { key: "birth_place", en: "Place of birth", gu: "જન્મ સ્થળ" },
      { key: "gender", en: "Gender", gu: "જાતિ", type: "select", options: GENDERS },
      { key: "religion", en: "Religion", gu: "ધર્મ" },
      { key: "caste", en: "Caste", gu: "જ્ઞાતિ" },
      { key: "caste_category", en: "Category", gu: "કેટેગરી", type: "select", options: CATEGORIES },
      { key: "nationality", en: "Nationality", gu: "રાષ્ટ્રીયતા" },
      { key: "mother_tongue", en: "Mother tongue", gu: "માતૃભાષા" },
      { key: "aadhaar", en: "Aadhaar (12 digits)", gu: "આધાર નં. (૧૨ અંક)", sensitive: true },
      { key: "udise_student_id", en: "UDISE+ student ID (PEN)", gu: "યુ-ડાયસ વિદ્યાર્થી નં. (PEN)" },
      { key: "address", en: "Address", gu: "સરનામું", type: "textarea" },
      { key: "remarks", en: "Remarks", gu: "શેરો", type: "textarea" },
    ],
  },
];

export const ALL_STUDENT_FIELDS = STUDENT_SECTIONS.flatMap((s) => s.fields);

export const CERT_KINDS = [
  { value: "lc", en: "Leaving certificate", gu: "શાળા છોડ્યાનું પ્રમાણપત્ર" },
  { value: "bonafide", en: "Bonafide certificate", gu: "બોનાફાઇડ પ્રમાણપત્ર" },
  { value: "character", en: "Character certificate", gu: "ચારિત્ર્ય પ્રમાણપત્ર" },
] as const;

export function optLabel(opts: { value: string; en: string; gu: string }[], v: string | null | undefined, lang: string) {
  const o = opts.find((x) => x.value === v);
  return o ? (lang === "gu" ? o.gu : o.en) : (v ?? "");
}

export function studentName(s: { name_en?: string | null; name_gu?: string | null } | null | undefined, lang: string) {
  if (!s) return "";
  return (lang === "gu" ? s.name_gu || s.name_en : s.name_en || s.name_gu) ?? "";
}

const SCHOOL_KEY = "scp.school";
export function storedSchool(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(SCHOOL_KEY);
}
export function storeSchool(id: string) {
  localStorage.setItem(SCHOOL_KEY, id);
}
