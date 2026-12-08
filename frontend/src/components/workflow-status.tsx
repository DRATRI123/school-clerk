"use client";

// Workflow status on record pages (leave, service book, pension): the latest instance
// of each record with its current step and a link to the open task, and whether an
// approved workflow is required (then the direct approve buttons are hidden).

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { GitBranch, Send } from "lucide-react";
import Link from "next/link";

import { errorText, useToast } from "@/components/providers";
import { Badge, Button } from "@/components/ui";
import { api } from "@/lib/api";
import { pick, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

export type WfEntity = "leave_application" | "service_event" | "pension_case";

export type WfRecordInfo = {
  instance_id: string;
  status: "in_progress" | "returned" | "approved" | "rejected" | "cancelled";
  definition_key: string;
  task_id: string | null;
  step_key: string | null;
  step_name_en: string | null;
  step_name_gu: string | null;
  assigned_role: string | null;
};

export type WfRecords = { entity: WfEntity; required: boolean; records: Record<string, WfRecordInfo> };

export function useWorkflowRecords(entity: WfEntity) {
  const { can } = useSession();
  const q = useQuery<WfRecords>({
    queryKey: ["workflow-records", entity],
    queryFn: () => api(`/workflow/records/${entity}`),
    enabled: can("workflow.read"),
  });
  return { required: !!q.data?.required, records: q.data?.records ?? {} };
}

const TONE = { in_progress: "warning", returned: "info", approved: "success", rejected: "danger", cancelled: "neutral" } as const;
const LABEL = {
  in_progress: "wfiInWorkflow",
  returned: "wfiReturned",
  approved: "wfiApproved",
  rejected: "wfiRejected",
  cancelled: "wfiCancelled",
} as const;

/** Badge with the workflow status and current step, a link to the open task, and —
 * when a workflow is required but none is running — a button to send the record. */
export function WorkflowStatus({
  entity,
  recordId,
  info,
  required,
  pending,
}: {
  entity: WfEntity;
  recordId: string;
  info?: WfRecordInfo;
  required: boolean;
  pending: boolean;
}) {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const qc = useQueryClient();
  const start = useMutation({
    mutationFn: () => api("/workflow/instances", { method: "POST", body: { entity, record_id: recordId } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["workflow-records", entity] }),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const running = info && (info.status === "in_progress" || info.status === "returned");
  if (info && (running || !pending)) {
    return (
      <span className="inline-flex flex-wrap items-center gap-1" data-testid="workflow-status">
        <Badge tone={TONE[info.status]}>
          <GitBranch size={12} className="mr-1" />
          {t(LABEL[info.status])}
          {info.step_key ? `: ${pick(info, "step_name", lang)}` : ""}
        </Badge>
        {info.task_id ? (
          <Link href={`/workflow/?task=${info.task_id}`} className="text-xs text-primary hover:underline" data-testid="workflow-task-link">
            {t("wfiOpenTask")}
          </Link>
        ) : (
          info.status === "returned" && (
            <Link href="/workflow/" className="text-xs text-primary hover:underline">
              {t("workflow")}
            </Link>
          )
        )}
      </span>
    );
  }
  if (required && pending && can("workflow.act")) {
    return (
      <Button size="sm" variant="secondary" onClick={() => start.mutate()} disabled={start.isPending} data-testid="workflow-send">
        <Send size={14} /> {t("wfiSend")}
      </Button>
    );
  }
  return null;
}
