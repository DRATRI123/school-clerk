// Mirrors backend app/forms/schema.py (FormDefinitionSchema).

export type Option = { value: string; label_en: string; label_gu?: string | null; parent?: string | null };

export type FieldDef = {
  key: string;
  type: string;
  label_en: string;
  label_gu?: string | null;
  required?: boolean;
  readonly?: boolean;
  hidden?: boolean;
  visible_if?: string | null;
  width?: number;
  precision?: number | null;
  formula?: string | null;
  source?: string | null;
  source_mode?: "prefill" | "live";
  options?: Option[] | null;
  depends_on?: string | null;
  columns?: FieldDef[] | null;
  default?: unknown;
};

export type FormDef = {
  key: string;
  title_en: string;
  title_gu?: string | null;
  entity?: string | null;
  fields: FieldDef[];
  layout: { key: string; title_en: string; title_gu?: string | null; fields: string[] }[];
};

type T = { type: string; en: string; gu: string; group: "basic" | "selection" | "advanced" };

export const FIELD_TYPES: T[] = [
  { type: "text", en: "Text", gu: "લખાણ", group: "basic" },
  { type: "long_text", en: "Long text", gu: "લાંબુ લખાણ", group: "basic" },
  { type: "number", en: "Number", gu: "સંખ્યા", group: "basic" },
  { type: "decimal", en: "Decimal", gu: "દશાંશ", group: "basic" },
  { type: "currency", en: "Amount (₹)", gu: "રકમ (₹)", group: "basic" },
  { type: "percentage", en: "Percentage", gu: "ટકાવારી", group: "basic" },
  { type: "date", en: "Date", gu: "તારીખ", group: "basic" },
  { type: "time", en: "Time", gu: "સમય", group: "basic" },
  { type: "email", en: "Email", gu: "ઇમેઇલ", group: "basic" },
  { type: "mobile", en: "Mobile", gu: "મોબાઇલ", group: "basic" },
  { type: "dropdown", en: "Dropdown", gu: "ડ્રોપડાઉન", group: "selection" },
  { type: "multi_select", en: "Multi-select", gu: "બહુ પસંદગી", group: "selection" },
  { type: "radio", en: "Radio", gu: "રેડિયો", group: "selection" },
  { type: "checkbox", en: "Checkbox", gu: "ચેકબોક્સ", group: "selection" },
  { type: "yes_no", en: "Yes / No", gu: "હા / ના", group: "selection" },
  { type: "formula", en: "Formula", gu: "ફોર્મ્યુલા", group: "advanced" },
  { type: "employee_lookup", en: "Employee lookup", gu: "કર્મચારી શોધ", group: "advanced" },
  { type: "school_lookup", en: "School lookup", gu: "શાળા શોધ", group: "advanced" },
  { type: "repeating_table", en: "Repeating table", gu: "પુનરાવર્તિત કોષ્ટક", group: "advanced" },
  { type: "signature", en: "Signature", gu: "સહી", group: "advanced" },
  { type: "approval", en: "Approval", gu: "મંજૂરી", group: "advanced" },
];

export const TYPE_INFO = Object.fromEntries(FIELD_TYPES.map((t) => [t.type, t]));
export const HAS_OPTIONS = new Set(["dropdown", "multi_select", "radio", "dependent_dropdown"]);
export const NUMERIC = new Set(["number", "decimal", "currency", "percentage"]);

export function newField(type: string, existing: string[]): FieldDef {
  let n = existing.length + 1;
  let key = `${type}_${n}`;
  while (existing.includes(key)) key = `${type}_${++n}`;
  const info = TYPE_INFO[type];
  const f: FieldDef = { key, type, label_en: info?.en ?? type, label_gu: info?.gu ?? null, width: 6 };
  if (type === "formula") f.formula = "0";
  if (HAS_OPTIONS.has(type)) f.options = [{ value: "a", label_en: "Option A", label_gu: "વિકલ્પ A" }];
  if (type === "repeating_table") {
    f.width = 12;
    f.columns = [
      { key: "item", type: "text", label_en: "Item", label_gu: "વિગત" },
      { key: "amount", type: "currency", label_en: "Amount", label_gu: "રકમ" },
    ];
  }
  if (type === "long_text") f.width = 12;
  return f;
}

/** Keep a single layout section in step with field order (the builder's canvas is one section). */
export function withLayout(def: FormDef): FormDef {
  return { ...def, layout: [{ key: "main", title_en: def.title_en, title_gu: def.title_gu, fields: def.fields.map((f) => f.key) }] };
}

export const EMPTY_FORM: FormDef = { key: "new_form", title_en: "New form", title_gu: "નવું ફોર્મ", entity: "employee", fields: [], layout: [] };
