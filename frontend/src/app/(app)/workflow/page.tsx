"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, Plus, Upload } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, Dialog, Empty, Field, PageHeader, Select, Spinner, Tabs, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { type Key, pick, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { DEF_TONE, TASK_TONE, type WfAction, type WfDefinition, type WfMeta, type WfTask } from "@/lib/workflow";

const TASK_STATUS_LABEL: Record<WfTask["status"], Key> = {
  open: "wfStatusOpen",
  done: "wfStatusDone",
  returned: "wfStatusReturned",
  cancelled: "cancelled",
};
const ACTION_LABEL: Record<WfAction, Key> = { approve: "approve", reject: "reject", return: "wfReturn", comment: "wfAddComment" };

function useWfMeta() {
  return useQuery<WfMeta>({ queryKey: ["workflow-meta"], queryFn: () => api("/workflow/meta") });
}

function entityLabel(meta: WfMeta | undefined, key: string, lang: string) {
  const e = meta?.entities.find((x) => x.key === key);
  return e ? (lang === "gu" ? e.label_gu : e.label_en) : key;
}

function roleLabel(meta: WfMeta | undefined, key: string, lang: string) {
  const r = meta?.roles.find((x) => x.key === key);
  return r ? pick(r, "name", lang as "gu" | "en") : key;
}

function ActDialog({ taskId, onClose }: { taskId: string; onClose: () => void }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const meta = useWfMeta();
  const [comment, setComment] = useState("");
  const task = useQuery<WfTask>({ queryKey: ["workflow-task", taskId], queryFn: () => api(`/workflow/tasks/${taskId}`) });
  const act = useMutation({
    mutationFn: (action: WfAction) => api(`/workflow/tasks/${taskId}/act`, { method: "POST", body: { action, comment: comment || null } }),
    onSuccess: (_d, action) => {
      qc.invalidateQueries({ queryKey: ["workflow-inbox"] });
      qc.invalidateQueries({ queryKey: ["workflow-task", taskId] });
      qc.invalidateQueries({ queryKey: ["notifications-unread"] });
      toast(t(ACTION_LABEL[action]));
      setComment("");
      if (action !== "comment") onClose();
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  const d = task.data;
  const facts = Object.entries(d?.instance?.facts ?? {}).filter(([, v]) => v !== null && v !== "" && typeof v !== "object");
  return (
    <Dialog open onClose={onClose} title={d ? pick(d.instance, "title", lang) : t("wfAct")} wide>
      {!d ? (
        <Spinner />
      ) : (
        <div className="flex flex-col gap-4">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <Badge tone={TASK_TONE[d.status]}>{t(TASK_STATUS_LABEL[d.status])}</Badge>
            <span>
              {t("wfStep")}: <b>{pick(d, "name", lang)}</b> · {roleLabel(meta.data, d.assigned_role, lang)}
            </span>
            {d.due_date && (
              <span className={d.overdue ? "text-danger" : "text-muted"}>
                {t("wfDue")}: {fmtDate(d.due_date)} {d.overdue && `(${t("wfOverdue")})`}
              </span>
            )}
            {d.record_link && (
              <Link href={d.record_link} className="ml-auto inline-flex items-center gap-1 text-primary hover:underline">
                <ExternalLink size={14} /> {t("wfOpenRecord")}
              </Link>
            )}
          </div>
          {facts.length > 0 && (
            <div className="rounded-lg border border-border">
              <div className="border-b border-border px-3 py-1.5 text-xs font-medium text-muted">{t("wfDetails")}</div>
              <table className="w-full text-sm">
                <tbody>
                  {facts.slice(0, 30).map(([k, v]) => (
                    <tr key={k} className="border-t border-border first:border-0">
                      <td className="px-3 py-1 text-muted">{k}</td>
                      <td className="px-3 py-1 tabular">{String(v)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {d.status === "open" && (
            <>
              {!d.can_act && <Alert tone="warning">{t("wfCannotAct")}</Alert>}
              <Field label={t("wfComment")} hint={t("wfCommentNeeded")}>
                <Textarea rows={3} value={comment} onChange={(e) => setComment(e.target.value)} data-testid="wf-comment" />
              </Field>
              <div className="flex flex-wrap gap-2">
                {d.can_act && (
                  <>
                    <Button onClick={() => act.mutate("approve")} disabled={act.isPending} data-testid="wf-approve">
                      {t("approve")}
                    </Button>
                    <Button variant="secondary" onClick={() => act.mutate("return")} disabled={act.isPending || !comment.trim()}>
                      {t("wfReturn")}
                    </Button>
                    <Button variant="danger" onClick={() => act.mutate("reject")} disabled={act.isPending || !comment.trim()}>
                      {t("reject")}
                    </Button>
                  </>
                )}
                <Button variant="ghost" onClick={() => act.mutate("comment")} disabled={act.isPending || !comment.trim()}>
                  {t("wfAddComment")}
                </Button>
              </div>
            </>
          )}
          {d.comment && (
            <p className="text-sm">
              <span className="text-muted">{t("wfComment")}:</span> {d.comment}
            </p>
          )}
        </div>
      )}
    </Dialog>
  );
}

function Inbox() {
  const { t, lang } = useI18n();
  const { can, workspace } = useSession();
  const params = useSearchParams();
  const meta = useWfMeta();
  const [status, setStatus] = useState("open");
  const [entity, setEntity] = useState("");
  const [overdue, setOverdue] = useState(false);
  const [allRoles, setAllRoles] = useState(false);
  // the ?task= link from a notification opens that task until the user picks another or closes it
  const [chosen, setChosen] = useState<string | null | undefined>(undefined);
  const openId = chosen === undefined ? params.get("task") : chosen;
  const manager = can("workflow.manage") || workspace?.role === "owner";
  const inbox = useQuery<{ tasks: WfTask[] }>({
    queryKey: ["workflow-inbox", status, entity, overdue, allRoles],
    queryFn: () =>
      api("/workflow/inbox", { query: { status, entity: entity || undefined, overdue: overdue || undefined, all_roles: allRoles || undefined } }),
  });
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <Select value={status} onChange={(e) => setStatus(e.target.value)} className="w-40" aria-label="status">
          <option value="open">{t("wfStatusOpen")}</option>
          <option value="done">{t("wfStatusDone")}</option>
          <option value="returned">{t("wfStatusReturned")}</option>
          <option value="cancelled">{t("cancelled")}</option>
          <option value="all">{t("wfAllStatuses")}</option>
        </Select>
        <Select value={entity} onChange={(e) => setEntity(e.target.value)} className="w-56" aria-label={t("wfAppliesTo")}>
          <option value="">{t("wfAllEntities")}</option>
          {meta.data?.entities.map((e) => (
            <option key={e.key} value={e.key}>
              {lang === "gu" ? e.label_gu : e.label_en}
            </option>
          ))}
        </Select>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={overdue} onChange={(e) => setOverdue(e.target.checked)} /> {t("wfOverdueOnly")}
        </label>
        {manager && (
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={allRoles} onChange={(e) => setAllRoles(e.target.checked)} /> {t("wfAllRoles")}
          </label>
        )}
      </div>
      <Card>
        {inbox.isLoading ? (
          <Empty>
            <Spinner />
          </Empty>
        ) : !inbox.data?.tasks.length ? (
          <Empty>{t("noData")}</Empty>
        ) : (
          <table className="w-full text-sm">
            <tbody>
              {inbox.data.tasks.map((x) => (
                <tr key={x.id} className="border-t border-border first:border-0" data-testid="wf-task">
                  <td className="px-5 py-2">
                    <button className="text-left font-medium hover:underline" onClick={() => setChosen(x.id)}>
                      {pick(x.instance, "title", lang)}
                    </button>
                    <div className="text-xs text-muted">
                      {entityLabel(meta.data, x.instance?.entity ?? "", lang)} · {x.instance?.submitted_at && fmtDate(x.instance.submitted_at.slice(0, 10))}
                    </div>
                  </td>
                  <td className="px-2">
                    {pick(x, "name", lang)}
                    <div className="text-xs text-muted">{roleLabel(meta.data, x.assigned_role, lang)}</div>
                  </td>
                  <td className="whitespace-nowrap px-2 tabular">
                    {x.due_date ? fmtDate(x.due_date) : "—"} {x.overdue && <Badge tone="danger">{t("wfOverdue")}</Badge>}
                  </td>
                  <td className="px-2">
                    <Badge tone={TASK_TONE[x.status]}>{t(TASK_STATUS_LABEL[x.status])}</Badge>
                  </td>
                  <td className="whitespace-nowrap px-5 text-right">
                    {x.record_link && (
                      <Link href={x.record_link} className="mr-2 inline-flex text-muted hover:text-foreground" aria-label={t("wfOpenRecord")}>
                        <ExternalLink size={14} />
                      </Link>
                    )}
                    <Button size="sm" variant={x.status === "open" && x.can_act ? "primary" : "secondary"} onClick={() => setChosen(x.id)}>
                      {t("wfAct")}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      {openId && <ActDialog key={openId} taskId={openId} onClose={() => setChosen(null)} />}
    </div>
  );
}

function Definitions() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const router = useRouter();
  const { can } = useSession();
  const meta = useWfMeta();
  const defs = useQuery<WfDefinition[]>({ queryKey: ["workflow-defs"], queryFn: () => api("/workflow/definitions") });
  const sample = useMutation({
    mutationFn: () => api("/workflow/definitions/import-sample", { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["workflow-defs"] }),
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <div className="flex flex-col gap-4">
      {can("workflow.manage") && (
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => router.push("/workflow/definition/")}>
            <Plus size={16} /> {t("wfNew")}
          </Button>
          <Button variant="secondary" onClick={() => sample.mutate()} disabled={sample.isPending}>
            <Upload size={16} /> {t("wfImportSample")}
          </Button>
        </div>
      )}
      <Card>
        {defs.isLoading ? (
          <Empty>
            <Spinner />
          </Empty>
        ) : !defs.data?.length ? (
          <Empty>{t("noData")}</Empty>
        ) : (
          <table className="w-full text-sm">
            <tbody>
              {defs.data.map((d) => (
                <tr key={d.id} className="border-t border-border first:border-0" data-testid="wf-def">
                  <td className="px-5 py-2">
                    <Link href={`/workflow/definition/?id=${d.id}`} className="font-medium hover:underline">
                      {pick(d, "name", lang)}
                    </Link>
                    <div className="text-xs text-muted">
                      {d.key} · {t("wfVersion")} {d.def_version}
                    </div>
                  </td>
                  <td className="px-2">{entityLabel(meta.data, d.entity, lang)}</td>
                  <td className="px-2 tabular">
                    {d.definition.steps.length} {t("wfSteps")}
                  </td>
                  <td className="px-5 text-right">
                    <Badge tone={DEF_TONE[d.status]}>{t(d.status === "retired" ? "wfRetired" : d.status)}</Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}

function WorkflowPage() {
  const { t } = useI18n();
  const [tab, setTab] = useState<"inbox" | "defs">("inbox");
  return (
    <>
      <PageHeader title={t("workflow")} />
      <Tabs
        tabs={[
          { id: "inbox", label: t("wfInbox") },
          { id: "defs", label: t("wfDefinitions") },
        ]}
        value={tab}
        onChange={setTab}
      />
      {tab === "inbox" ? <Inbox /> : <Definitions />}
    </>
  );
}

export default function Page() {
  return (
    <Suspense>
      <WorkflowPage />
    </Suspense>
  );
}
