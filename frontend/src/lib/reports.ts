// Types for the report builder (mirrors backend app/reports/query.py and api/reports.py).

export type MetaField = {
  path: string;
  entity: string;
  label_en: string;
  label_gu: string;
  kind: "text" | "decimal" | "number" | "date" | "datetime" | "boolean" | "uuid";
  type: string;
  sensitive: boolean;
  filterable: boolean;
  aggregatable: boolean;
};

export type MetaEntity = { entity: string; label_en: string; label_gu: string; fields: MetaField[] };

export type ReportMeta = {
  entities: MetaEntity[];
  operators: string[];
  relative_periods: string[];
  aggregates: AggFn[];
  can_design: boolean;
  can_see_sensitive: boolean;
};

export type AggFn = "count" | "sum" | "avg" | "min" | "max";

export type ReportFilter = { field: string; op: string; value?: unknown; value2?: unknown; param?: string };
export type ReportAggregate = { fn: AggFn; field?: string | null };

export type ReportQuery = {
  entity: string;
  columns: { field: string }[];
  filters: ReportFilter[];
  match: "all" | "any";
  group_by: string[];
  aggregates: ReportAggregate[];
  sort: { field: string; direction: "asc" | "desc" }[];
  limit: number;
  chart?: { type: "bar" | "line" | "pie" } | null;
};

export type SavedReport = {
  id: string;
  version: number;
  name_en: string;
  name_gu: string | null;
  description: string | null;
  entity: string;
  shared: boolean;
  owner_id: string | null;
  definition: ReportQuery;
  is_mine: boolean;
  can_run: boolean;
};

export type ResultColumn = { key: string; label_en: string; label_gu: string; type: string; masked?: boolean; fn?: string };

export type ReportResult = {
  entity: string;
  entity_label_en: string;
  entity_label_gu: string;
  columns: ResultColumn[];
  group_columns: ResultColumn[];
  aggregate_columns: ResultColumn[];
  rows: Record<string, unknown>[];
  groups: {
    key: Record<string, unknown>;
    label: string;
    count: number;
    aggregates: Record<string, unknown>;
    rows: Record<string, unknown>[];
  }[];
  grand_total: Record<string, unknown> | null;
  total_rows: number;
  truncated: boolean;
  chart: { type: "bar" | "line" | "pie"; labels: string[]; series: { key: string; label_en: string; label_gu: string; data: (string | number | null)[] }[] } | null;
  notice_en: string;
  notice_gu: string;
  as_of: string;
};

export const aggKey = (a: ReportAggregate) => (a.field ? `${a.fn}__${a.field.replaceAll(".", "__")}` : a.fn);

export const emptyQuery = (entity: string): ReportQuery => ({
  entity,
  columns: [],
  filters: [],
  match: "all",
  group_by: [],
  aggregates: [],
  sort: [],
  limit: 500,
  chart: { type: "bar" },
});

/** Indian digit grouping on the decimal string itself (no float rounding): 1234567.5 → 12,34,567.50 */
export function indianNumber(v: unknown, decimals: number): string {
  if (v === null || v === undefined || v === "") return "";
  const s = String(v);
  const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(s);
  if (!m) return s;
  const [, sign, int, frac = ""] = m;
  const last3 = int.slice(-3);
  const rest = int.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",");
  const grouped = rest ? `${rest},${last3}` : last3;
  const f = decimals ? "." + (frac + "0".repeat(decimals)).slice(0, decimals) : "";
  return sign + grouped + f;
}

export function fmtCell(v: unknown, type: string): string {
  if (v === null || v === undefined) return "";
  if (type === "currency" || type === "decimal") return indianNumber(v, 2);
  if (type === "number") return indianNumber(v, 0);
  if (type === "date" && typeof v === "string" && /^\d{4}-\d{2}-\d{2}/.test(v)) {
    const [y, m, d] = v.slice(0, 10).split("-");
    return `${d}/${m}/${y}`;
  }
  return String(v);
}

export const NUMERIC_TYPES = new Set(["currency", "decimal", "number"]);

export const OPS_NEEDING_TWO = new Set(["between"]);
export const OPS_WITHOUT_VALUE = new Set(["is_empty", "not_empty"]);

export const OP_LABELS: Record<string, [string, string]> = {
  eq: ["equals", "બરાબર"],
  ne: ["not equal", "બરાબર નહીં"],
  lt: ["less than", "થી ઓછું"],
  lte: ["at most", "વધુમાં વધુ"],
  gt: ["more than", "થી વધુ"],
  gte: ["at least", "ઓછામાં ઓછું"],
  between: ["between", "વચ્ચે"],
  in: ["one of (comma separated)", "આમાંથી કોઈ (અલ્પવિરામથી)"],
  not_in: ["none of", "આમાંથી કોઈ નહીં"],
  contains: ["contains", "સમાવે છે"],
  starts_with: ["starts with", "થી શરૂ થાય"],
  is_empty: ["is empty", "ખાલી છે"],
  not_empty: ["is not empty", "ખાલી નથી"],
  relative: ["period", "સમયગાળો"],
};

export const PERIOD_LABELS: Record<string, [string, string]> = {
  today: ["Today", "આજે"],
  yesterday: ["Yesterday", "ગઈકાલે"],
  tomorrow: ["Tomorrow", "આવતીકાલે"],
  this_week: ["This week", "આ અઠવાડિયું"],
  last_week: ["Last week", "ગયું અઠવાડિયું"],
  this_month: ["This month", "આ મહિનો"],
  last_month: ["Last month", "ગયો મહિનો"],
  next_month: ["Next month", "આવતો મહિનો"],
  this_year: ["This year", "આ વર્ષ"],
  last_year: ["Last year", "ગયું વર્ષ"],
  next_year: ["Next year", "આવતું વર્ષ"],
  this_fy: ["This financial year", "આ નાણાકીય વર્ષ"],
  last_fy: ["Last financial year", "ગયું નાણાકીય વર્ષ"],
  next_fy: ["Next financial year", "આવતું નાણાકીય વર્ષ"],
  last_7_days: ["Last 7 days", "છેલ્લા ૭ દિવસ"],
  last_30_days: ["Last 30 days", "છેલ્લા ૩૦ દિવસ"],
  last_90_days: ["Last 90 days", "છેલ્લા ૯૦ દિવસ"],
  next_30_days: ["Next 30 days", "આગામી ૩૦ દિવસ"],
  next_90_days: ["Next 90 days", "આગામી ૯૦ દિવસ"],
  next_365_days: ["Next 365 days", "આગામી ૩૬૫ દિવસ"],
};

export const AGG_LABELS: Record<AggFn, [string, string]> = {
  count: ["Count", "સંખ્યા"],
  sum: ["Sum", "સરવાળો"],
  avg: ["Average", "સરેરાશ"],
  min: ["Minimum", "ન્યૂનતમ"],
  max: ["Maximum", "મહત્તમ"],
};
