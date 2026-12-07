// Types for the workflow engine (mirrors backend app/workflow and api/workflow.py).

export type WfAction = "approve" | "reject" | "return" | "comment";

export type WfStep = {
  key: string;
  name_en: string;
  name_gu?: string | null;
  role: string;
  same_school?: boolean;
  actions: WfAction[];
  condition?: string | null;
  sla_days?: number | null;
};

export type WfDefinition = {
  id: string;
  version: number;
  key: string;
  def_version: number;
  entity: string;
  name_en: string;
  name_gu: string | null;
  status: "draft" | "approved" | "retired";
  approval_note: string | null;
  approved_at: string | null;
  definition: { description_en?: string | null; description_gu?: string | null; steps: WfStep[] };
};

export type WfTask = {
  id: string;
  version: number;
  instance_id: string;
  step_index: number;
  step_key: string;
  name_en: string;
  name_gu: string | null;
  assigned_role: string;
  assignee_user_id: string | null;
  status: "open" | "done" | "returned" | "cancelled";
  action: string | null;
  acted_by: string | null;
  acted_at: string | null;
  comment: string | null;
  due_date: string | null;
  overdue: boolean;
  can_act?: boolean;
  record_link?: string | null;
  instance?: {
    id: string;
    entity: string;
    record_id: string;
    title_en: string;
    title_gu: string | null;
    status: string;
    submitted_by: string | null;
    submitted_at: string | null;
    facts: Record<string, unknown>;
  };
};

export type WfInstance = {
  id: string;
  status: "in_progress" | "returned" | "approved" | "rejected" | "cancelled";
  title_en: string;
  title_gu: string | null;
  history: { at: string; by: string; step: string | null; action: string; comment?: string | null }[];
  tasks: WfTask[];
  record_link: string | null;
};

export type WfMeta = {
  entities: { key: string; label_en: string; label_gu: string; has_hook: boolean }[];
  roles: { key: string; name_en: string; name_gu: string | null }[];
  actions: WfAction[];
};

export type AppNotification = {
  id: string;
  kind: string;
  title_en: string;
  title_gu: string | null;
  link: string | null;
  read_at: string | null;
  updated_at: string;
};

export const TASK_TONE = { open: "warning", done: "success", returned: "info", cancelled: "neutral" } as const;
export const DEF_TONE = { draft: "warning", approved: "success", retired: "neutral" } as const;
