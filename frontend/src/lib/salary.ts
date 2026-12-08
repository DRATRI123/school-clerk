// Types for the salary module (mirrors backend app/salary/pack.py and api/salary.py).

import { fmtMoney } from "./employee-fields";

export type HeadKind = "earning" | "deduction" | "employer";

export type HeadMeta = {
  key: string;
  kind: HeadKind;
  label_en: string;
  label_gu?: string | null;
  short_en?: string | null;
  short_gu?: string | null;
  manual: boolean;
  overridable: boolean;
  rounding: string;
};

export type InputMeta = { key: string; label_en: string; label_gu?: string | null; type: string; source?: string | null };

export type Override = { value: string; reason: string; by: string; at: string };

export type Computed = {
  ok: boolean;
  kind: "regular" | "arrear";
  heads: Record<string, string | null>;
  totals: { gross?: string; total_deductions?: string; net?: string; employer_total?: string };
  values?: Record<string, unknown>;
  errors?: Record<string, unknown>;
  analysis_errors?: { field?: string; message?: string }[];
  warnings?: { month: string; code: string }[];
  months?: { year: number; month: number; source: string; difference: Record<string, string> }[];
  master?: { employee?: Record<string, string | null>; pay?: Record<string, string | null> };
};

export type Line = {
  id: string;
  version: number;
  run_id: string;
  employee_id: string;
  inputs: Record<string, string>;
  overrides: Record<string, Override>;
  computed: Computed;
  status: "open" | "frozen";
  remarks: string | null;
  employee_code?: string | null;
  name_gu?: string | null;
  name_en?: string | null;
  designation?: string | null;
};

export type RunStatus = "draft" | "checked" | "locked";

export type Run = {
  id: string;
  version: number;
  kind: "regular" | "arrear";
  year: number;
  month: number;
  title: string | null;
  school_id: string | null;
  school?: { id: string; name_en: string; name_gu: string | null } | null;
  school_name_gu?: string | null;
  school_name_en?: string | null;
  city_class: string;
  status: RunStatus;
  period_from: string | null;
  period_to: string | null;
  checked_by: string | null;
  checked_at: string | null;
  locked_at: string | null;
  totals: { gross?: string; total_deductions?: string; net?: string; employees?: number; lines_with_errors?: number; heads?: Record<string, string> };
  remarks: string | null;
  pack?: { id: string; key: string; version: number; name_en: string; name_gu: string | null };
  heads?: HeadMeta[];
  inputs_meta?: InputMeta[];
  city_classes?: string[];
  lines?: Line[];
  notice_en?: string;
  notice_gu?: string;
};

export type SalaryPack = {
  id: string;
  version: number;
  key: string;
  pack_version: number;
  name_en: string;
  name_gu: string | null;
  state: string;
  effective_from: string;
  effective_to: string | null;
  status: "draft" | "approved" | "retired";
  approval_note: string | null;
  heads?: number;
  definition?: SalaryPackDefinition;
  analysis_errors?: { field?: string; message?: string }[];
};

export type SalaryPackDefinition = {
  description_en?: string;
  description_gu?: string;
  disclaimer_en?: string;
  disclaimer_gu?: string;
  parameters: { key: string; type: string; value: unknown; label_en: string; label_gu?: string; reference?: string; note?: string }[];
  heads: { key: string; kind: HeadKind; formula?: string; manual?: boolean; label_en: string; label_gu?: string; rounding?: { mode: string; to: number | string } }[];
  [k: string]: unknown;
};

export const RUN_TONE = { draft: "warning", checked: "info", locked: "success" } as const;

export const money = (v?: string | number | null) => (v === null || v === undefined || v === "" ? "" : fmtMoney(v));

export const headLabel = (h: HeadMeta, lang: string, short = false) =>
  lang === "gu" ? (short && h.short_gu) || h.label_gu || h.label_en : (short && h.short_en) || h.label_en;

export const MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const MONTHS_GU = ["જાન્યુ", "ફેબ્રુ", "માર્ચ", "એપ્રિલ", "મે", "જૂન", "જુલાઈ", "ઓગસ્ટ", "સપ્ટે", "ઓક્ટો", "નવે", "ડિસે"];
export const monthName = (m: number, lang: string) => (lang === "gu" ? MONTHS_GU : MONTHS_EN)[m - 1] ?? String(m);

// ---------------------------------------------------------------- income tax (api/salary_tax.py)
export type Regime = "old" | "new";

export type TaxPack = {
  id: string;
  version: number;
  key: string;
  pack_version: number;
  fy: number;
  fy_label: string;
  name_en: string;
  name_gu: string | null;
  status: "draft" | "approved" | "retired";
  approval_note: string | null;
  definition?: Record<string, unknown>;
  errors?: { loc?: (string | number)[]; msg?: string }[];
  notice_en?: string;
  notice_gu?: string;
};

export type TaxDeclaration = {
  id: string;
  version: number;
  employee_id: string;
  fy: number;
  fy_label: string;
  regime: Regime;
  metro: boolean;
  rent_paid: string | null;
  other_income: string | null;
  other_income_note: string | null;
  investments: Record<string, string>;
  status: "draft" | "verified";
  remarks: string | null;
  employee_code?: string | null;
  name_gu?: string | null;
  name_en?: string | null;
};

export type TaxLine = {
  key: string;
  label_en: string;
  label_gu: string;
  section: string | null;
  amount: string | null;
  claimed?: string | null;
  cap?: string | null;
  rate?: string | null;
};

export type Projection = {
  employee: { id: string; name_gu: string | null; name_en: string | null; employee_code: string | null; designation: string | null };
  fy: number;
  fy_label: string;
  age: number | null;
  tax_pack: { id: string; version: number; status: string; name_en: string; name_gu: string | null; tds_head: string };
  declaration: TaxDeclaration | null;
  regime: Regime;
  months: { year: number; month: number; source: "drawn" | "arrear" | "projected"; gross: string | null; tds?: string | null; run_id?: string }[];
  results: Record<Regime, { regime: Regime; lines: TaxLine[]; total_income: string; total_tax: string; hra: Record<string, string> }>;
  annual_tax: string;
  tds_deducted: string;
  suggestion: { balance: string; months_left: number; monthly: string | null };
  cheaper_regime: Regime;
  draft_lines: { line_id: string; run_id: string; year: number; month: number; inputs: Record<string, string>; heads: Record<string, string> }[];
  warnings: { code: string; month?: string; keys?: string[] }[];
  notice_en: string;
  notice_gu: string;
};

export type TaxDeduction = { key: string; section: string; label_en: string; label_gu?: string; cap?: string | number | null; declared?: boolean };

export const currentFy = () => {
  const now = new Date();
  return now.getMonth() >= 3 ? now.getFullYear() : now.getFullYear() - 1;
};
