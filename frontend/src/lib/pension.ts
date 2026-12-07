// Types and formatting for the pension module (mirrors backend app/pension/rules.py).

import { fmtDate, fmtMoney } from "./employee-fields";
import type { Lang } from "./i18n";

export type Item = { key: string; label_en: string; label_gu?: string | null; reference?: string | null; note?: string | null };
export type Param = Item & { type: string; value: unknown };
export type PackInput = Item & { type: string; source?: string | null; source_mode?: string; required?: boolean; default?: unknown };
export type Rule = Item & { type: string; formula: string; precision?: number | null; overridable?: boolean; headline?: boolean };
export type CheckItem = Item & { required_if?: string };
export type PackDefinition = {
  description_en?: string | null;
  description_gu?: string | null;
  disclaimer_en?: string | null;
  disclaimer_gu?: string | null;
  references: { code: string; title?: string | null; date?: string | null }[];
  service: { non_qualifying_events: string[]; count_unapproved_entries: boolean };
  parameters: Param[];
  inputs: PackInput[];
  rules: Rule[];
  checklist: CheckItem[];
  retirement_date_rule?: string | null;
};
export type Pack = {
  id: string;
  key: string;
  pack_version: number;
  name_en: string;
  name_gu: string | null;
  scheme: string;
  state: string;
  effective_from: string;
  effective_to: string | null;
  status: "draft" | "approved" | "retired";
  approved_by: string | null;
  approved_at: string | null;
  approval_note: string | null;
  version: number;
  definition: PackDefinition;
  analysis_errors?: { field: string; message: string; code?: string }[];
};
export type CaseResult = {
  ok: boolean;
  values: Record<string, unknown>;
  errors: Record<string, { code: string; message: string }[]>;
  analysis_errors: { field: string; message: string }[];
  checklist: (CheckItem & { required: boolean; received: boolean; note?: string | null })[];
  missing_documents: string[];
  trace: { field: string; formula?: string; inputs?: Record<string, unknown>; result?: unknown; override?: boolean; reason?: string; error?: { message: string } }[];
  non_qualifying_periods: { event_type: string; from: string; to: string; days: number }[];
  rule_pack: { id: string; name_en: string; name_gu: string | null; version: number; status: string };
  notice_en: string;
  notice_gu: string;
};
export type PensionCase = {
  id: string;
  version: number;
  employee_id: string;
  retirement_type: string;
  inputs: Record<string, unknown>;
  overrides: Record<string, { value: unknown; reason: string; by: string; at: string }>;
  checklist: Record<string, { received?: boolean; note?: string }>;
  status: "draft" | "verified";
  verified_by: string | null;
  verified_at: string | null;
  remarks: string | null;
  result: CaseResult;
  pack: { id: string; key: string; version: number; status: string; name_en: string; name_gu: string | null; definition: PackDefinition };
  employee: { id: string; employee_code?: string; name_gu?: string; name_en?: string; designation?: string; date_of_birth?: string };
};

export const RETIREMENT_TYPES: { value: string; en: string; gu: string }[] = [
  { value: "superannuation", en: "Superannuation", gu: "વયનિવૃત્તિ" },
  { value: "voluntary", en: "Voluntary", gu: "સ્વૈચ્છિક" },
  { value: "invalid", en: "Invalid (medical)", gu: "અશક્તતા (તબીબી)" },
  { value: "compulsory", en: "Compulsory", gu: "ફરજિયાત" },
  { value: "death", en: "Death in service", gu: "સેવા દરમિયાન અવસાન" },
];

export function fmtValue(type: string, v: unknown, lang: Lang): string {
  if (v === null || v === undefined || v === "") return "—";
  if (type === "currency") return `₹ ${fmtMoney(v as string)}`;
  if (type === "date") return fmtDate(String(v));
  if (type === "percentage") return `${v}%`;
  if (type === "yes_no") return v === true || v === "true" ? (lang === "gu" ? "હા" : "Yes") : lang === "gu" ? "ના" : "No";
  return String(v);
}

export const label = (it: Item, lang: Lang) => (lang === "gu" ? it.label_gu || it.label_en : it.label_en);
