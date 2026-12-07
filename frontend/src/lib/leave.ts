// Types for the leave module (mirrors backend app/leave/policy.py and api/leave.py).

export type LeaveType = {
  key: string;
  label_en: string;
  label_gu?: string | null;
  keeps_balance: boolean;
  debit_from?: string | null;
  debit_factor?: string;
  half_days?: boolean;
  posts_to_service_book?: boolean;
  qualifying_for_pension?: boolean;
  max_balance?: string | null;
  note?: string | null;
  reference?: string | null;
  credit?: { mode: string; days: string; on: string[] };
  balance?: string;
  ledger?: { date: string; kind: string; days: string; balance: string; note: string; ref: string | null }[];
};

export type LeaveApp = {
  id: string;
  version: number;
  employee_id: string;
  leave_type: string;
  from_date: string;
  to_date: string;
  days: string;
  reason: string | null;
  status: "submitted" | "approved" | "rejected" | "cancelled";
  order_number: string | null;
  decision_note: string | null;
  service_event_id: string | null;
  employee_name_gu?: string | null;
  employee_name_en?: string | null;
  employee_code?: string | null;
};

export type LeavePolicy = {
  id: string;
  key: string;
  policy_version: number;
  name_en: string;
  name_gu: string | null;
  effective_from: string;
  status: "draft" | "approved" | "retired";
  approval_note: string | null;
  approved_at: string | null;
  version: number;
  definition: { description_en?: string; description_gu?: string; disclaimer_en?: string; disclaimer_gu?: string; types: LeaveType[] };
};

export const STATUS_TONE = { submitted: "warning", approved: "success", rejected: "danger", cancelled: "neutral" } as const;

export const typeLabel = (types: LeaveType[] | undefined, key: string, lang: string) => {
  const t = types?.find((x) => x.key === key);
  return t ? (lang === "gu" ? t.label_gu || t.label_en : t.label_en) : key;
};
