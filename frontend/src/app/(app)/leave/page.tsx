"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, Check, CopyPlus, Upload, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { useWorkflowRecords, WorkflowStatus } from "@/components/workflow-status";
import { Alert, Badge, Button, Card, CardHeader, Dialog, Empty, Field, PageHeader, Select, Spinner, Tabs, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { pick, useI18n } from "@/lib/i18n";
import { type LeaveApp, type LeavePolicy, type LeaveType, STATUS_TONE, typeLabel } from "@/lib/leave";
import { useSession } from "@/lib/session";

function usePolicyTypes() {
  const policies = useQuery<LeavePolicy[]>({ queryKey: ["leave-policies"], queryFn: () => api("/leave/policies") });
  const active = policies.data?.find((p) => p.status === "approved");
  return { policies, active, types: active?.definition.types };
}

function Applications() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const { can } = useSession();
  const { types, active, policies } = usePolicyTypes();
  const [status, setStatus] = useState<string>("submitted");
  const [rejecting, setRejecting] = useState<LeaveApp | null>(null);
  const [note, setNote] = useState("");
  const wf = useWorkflowRecords("leave_application");
  const apps = useQuery<LeaveApp[]>({ queryKey: ["leave-apps", status], queryFn: () => api("/leave/applications", { query: { status: status || undefined } }) });
  const done = () => {
    qc.invalidateQueries({ queryKey: ["leave-apps"] });
    qc.invalidateQueries({ queryKey: ["leave-employee"] });
    qc.invalidateQueries({ queryKey: ["workflow-records"] });
  };
  const approve = useMutation({
    mutationFn: (id: string) => api(`/leave/applications/${id}/approve`, { method: "POST", body: {} }),
    onSuccess: () => (done(), toast(t("approved"))),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const reject = useMutation({
    mutationFn: () => api(`/leave/applications/${rejecting!.id}/reject`, { method: "POST", body: { note } }),
    onSuccess: () => (done(), setRejecting(null), setNote("")),
    onError: (e) => toast(errorText(e), "danger"),
  });
  if (!policies.isLoading && !active) return <Alert tone="warning">{t("noLeavePolicy")}</Alert>;
  return (
    <div className="flex flex-col gap-4">
      <Select value={status} onChange={(e) => setStatus(e.target.value)} className="w-48">
        <option value="submitted">{t("submitted")}</option>
        <option value="approved">{t("approved")}</option>
        <option value="rejected">{t("rejected")}</option>
        <option value="cancelled">{t("cancelled")}</option>
        <option value="">—</option>
      </Select>
      {wf.required && <Alert tone="info">{t("wfiRequired")}</Alert>}
      <Card>
        {apps.isLoading ? (
          <Empty>
            <Spinner />
          </Empty>
        ) : !apps.data?.length ? (
          <Empty>{t("noData")}</Empty>
        ) : (
          <table className="w-full text-sm">
            <tbody>
              {apps.data.map((a) => (
                <tr key={a.id} className="border-t border-border first:border-0" data-testid="leave-app">
                  <td className="px-5 py-2">
                    <Link href={`/leave/employee/?id=${a.employee_id}`} className="font-medium hover:underline">
                      {(lang === "gu" ? a.employee_name_gu || a.employee_name_en : a.employee_name_en || a.employee_name_gu) ?? "—"}
                    </Link>
                    <div className="text-xs text-muted">{a.reason}</div>
                  </td>
                  <td className="px-2">{typeLabel(types, a.leave_type, lang)}</td>
                  <td className="whitespace-nowrap px-2 tabular">
                    {fmtDate(a.from_date)} – {fmtDate(a.to_date)}
                  </td>
                  <td className="px-2 text-right tabular">{a.days}</td>
                  <td className="px-2">
                    <Badge tone={STATUS_TONE[a.status]}>{t(a.status)}</Badge>{" "}
                    <WorkflowStatus entity="leave_application" recordId={a.id} info={wf.records[a.id]} required={wf.required} pending={a.status === "submitted"} />
                  </td>
                  <td className="whitespace-nowrap px-5 text-right">
                    {a.status === "submitted" && can("leave.approve") && !wf.required && (
                      <>
                        <Button size="sm" onClick={() => approve.mutate(a.id)} disabled={approve.isPending} aria-label={t("approve")}>
                          <Check size={14} /> {t("approve")}
                        </Button>{" "}
                        <Button size="sm" variant="ghost" onClick={() => setRejecting(a)} aria-label={t("reject")}>
                          <X size={14} />
                        </Button>
                      </>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <Dialog open={!!rejecting} onClose={() => setRejecting(null)} title={t("reject")}>
        <div className="flex flex-col gap-4">
          <Field label={t("reason")}>
            <Textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <Button variant="danger" onClick={() => reject.mutate()} disabled={note.trim().length < 3 || reject.isPending}>
            {t("reject")}
          </Button>
        </div>
      </Dialog>
    </div>
  );
}

type Reg = {
  year: number;
  as_of: string;
  types: LeaveType[];
  rows: {
    employee_id: string;
    employee_code: string | null;
    name_gu: string | null;
    name_en: string | null;
    balances: Record<string, { opening: string; credited: string; availed: string; lapsed: string; adjusted: string; closing: string }>;
    other_leave: Record<string, string>;
  }[];
};

function Register() {
  const { t, lang } = useI18n();
  const [year, setYear] = useState(new Date().getFullYear());
  const reg = useQuery<Reg>({ queryKey: ["leave-register", year], queryFn: () => api("/leave/register", { query: { year } }) });
  if (reg.error) return <Alert tone="warning">{errorText(reg.error)}</Alert>;
  const bal = reg.data?.types.filter((x) => x.keeps_balance) ?? [];
  const other = reg.data?.types.filter((x) => !x.keeps_balance && !x.debit_from) ?? [];
  const cols = ["opening", "credited", "availed", "lapsed", "closing"] as const;
  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center gap-3">
        <Select value={year} onChange={(e) => setYear(Number(e.target.value))} className="w-32" aria-label={t("year")}>
          {Array.from({ length: 8 }, (_, i) => new Date().getFullYear() - i).map((y) => (
            <option key={y}>{y}</option>
          ))}
        </Select>
        {reg.data && <span className="text-sm text-muted">{fmtDate(reg.data.as_of)}</span>}
      </div>
      <Card className="overflow-auto">
        {!reg.data ? (
          <Empty>
            <Spinner />
          </Empty>
        ) : (
          <table className="w-full text-sm" data-testid="leave-register">
            <thead className="bg-surface-2 text-xs">
              <tr>
                <th rowSpan={2} className="px-4 py-2 text-left">
                  {t("employee")}
                </th>
                {bal.map((b) => (
                  <th key={b.key} colSpan={cols.length} className="border-l border-border px-2 py-1">
                    {lang === "gu" ? b.label_gu || b.label_en : b.label_en}
                  </th>
                ))}
                {other.map((o) => (
                  <th key={o.key} rowSpan={2} className="border-l border-border px-2">
                    {lang === "gu" ? o.label_gu || o.label_en : o.label_en}
                  </th>
                ))}
              </tr>
              <tr className="text-muted">
                {bal.map((b) =>
                  cols.map((c, i) => (
                    <th key={b.key + c} className={i === 0 ? "border-l border-border px-2 font-normal" : "px-2 font-normal"}>
                      {t(c)}
                    </th>
                  )),
                )}
              </tr>
            </thead>
            <tbody>
              {reg.data.rows.map((r) => (
                <tr key={r.employee_id} className="border-t border-border">
                  <td className="px-4 py-2">
                    <Link href={`/leave/employee/?id=${r.employee_id}`} className="hover:underline">
                      {(lang === "gu" ? r.name_gu || r.name_en : r.name_en || r.name_gu) ?? "—"}
                    </Link>
                  </td>
                  {bal.map((b) =>
                    cols.map((c, i) => (
                      <td key={b.key + c} className={`px-2 text-right tabular ${i === 0 ? "border-l border-border" : ""} ${c === "closing" ? "font-semibold" : ""}`}>
                        {r.balances[b.key]?.[c] ?? ""}
                      </td>
                    )),
                  )}
                  {other.map((o) => (
                    <td key={o.key} className="border-l border-border px-2 text-right tabular">
                      {r.other_leave[o.key] ?? ""}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}

function Policies() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const { can } = useSession();
  const { policies } = usePolicyTypes();
  const [approving, setApproving] = useState<LeavePolicy | null>(null);
  const [note, setNote] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: ["leave-policies"] });
  const imp = useMutation({ mutationFn: () => api("/leave/policies/import-sample", { method: "POST" }), onSuccess: refresh, onError: (e) => toast(errorText(e), "danger") });
  const approve = useMutation({
    mutationFn: () => api(`/leave/policies/${approving!.id}/approve`, { method: "POST", body: { note } }),
    onSuccess: () => (refresh(), setApproving(null), qc.invalidateQueries()),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const newVersion = useMutation({ mutationFn: (id: string) => api(`/leave/policies/${id}/new-version`, { method: "POST" }), onSuccess: refresh, onError: (e) => toast(errorText(e), "danger") });
  return (
    <div className="flex flex-col gap-4">
      {can("leave.policy.manage") && (
        <div>
          <Button variant="secondary" onClick={() => imp.mutate()} disabled={imp.isPending} data-testid="import-leave-sample">
            <Upload size={16} /> {t("importLeaveSample")}
          </Button>
        </div>
      )}
      {(policies.data ?? []).map((p) => (
        <Card key={p.id} data-testid="leave-policy">
          <CardHeader
            title={`${pick(p, "name", lang)} · ${t("version")} ${p.policy_version}`}
            sub={`${p.key} · ${fmtDate(p.effective_from)} →${p.approval_note ? ` · ✓ ${p.approval_note}` : ""}`}
            actions={
              <>
                <Badge tone={p.status === "approved" ? "success" : p.status === "draft" ? "warning" : "neutral"}>
                  {p.status === "approved" ? t("approved") : p.status === "draft" ? t("draft") : p.status}
                </Badge>
                {p.status === "draft" && can("leave.policy.manage") && (
                  <Button size="sm" onClick={() => setApproving(p)} data-testid="approve-leave-policy">
                    <BadgeCheck size={14} /> {t("approvePolicy")}
                  </Button>
                )}
                {p.status !== "draft" && can("leave.policy.manage") && (
                  <Button size="sm" variant="secondary" onClick={() => newVersion.mutate(p.id)}>
                    <CopyPlus size={14} /> {t("newVersion")}
                  </Button>
                )}
              </>
            }
          />
          {p.status === "draft" && (
            <div className="px-5 pt-3">
              <Alert tone="warning">{lang === "gu" ? p.definition.disclaimer_gu || t("draftPackWarning") : p.definition.disclaimer_en || t("draftPackWarning")}</Alert>
            </div>
          )}
          <table className="w-full text-sm">
            <tbody>
              {p.definition.types.map((x) => (
                <tr key={x.key} className="border-t border-border first:border-0 align-top">
                  <td className="px-5 py-2 font-medium">{lang === "gu" ? x.label_gu || x.label_en : x.label_en}</td>
                  <td className="px-2 py-2 text-xs text-muted">
                    {x.credit?.mode === "periodic"
                      ? `+${x.credit.days} × ${x.credit.on.join(", ")}${x.max_balance ? ` · max ${x.max_balance}` : ""}`
                      : x.debit_from
                        ? `− ${x.debit_factor ?? 1} × ${x.debit_from}`
                        : t("noBalanceKept")}
                  </td>
                  <td className="px-2 py-2">
                    {x.posts_to_service_book !== false && <Badge>{t("postsToServiceBook")}</Badge>}{" "}
                    {x.qualifying_for_pension === false && <Badge tone="warning">{t("nonQualifyingShort")}</Badge>}
                  </td>
                  <td className="px-5 py-2 text-xs text-muted">
                    {x.reference} {x.note}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      ))}
      <Dialog open={!!approving} onClose={() => setApproving(null)} title={t("approvePolicy")}>
        <div className="flex flex-col gap-4">
          <Alert tone="warning">{t("draftPackWarning")}</Alert>
          <Field label={t("approvalNote")}>
            <Textarea rows={3} value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <Button onClick={() => approve.mutate()} disabled={note.trim().length < 5 || approve.isPending} data-testid="confirm-approve-leave">
            <BadgeCheck size={16} /> {t("approvePolicy")}
          </Button>
        </div>
      </Dialog>
    </div>
  );
}

export default function LeavePage() {
  const { t } = useI18n();
  const [tab, setTab] = useState<"apps" | "register" | "policy">("apps");
  return (
    <>
      <PageHeader title={t("leave")} />
      <Tabs
        value={tab}
        onChange={setTab}
        tabs={[
          { id: "apps", label: t("leaveApplications") },
          { id: "register", label: t("leaveRegister") },
          { id: "policy", label: t("leavePolicy") },
        ]}
      />
      {tab === "apps" && <Applications />}
      {tab === "register" && <Register />}
      {tab === "policy" && <Policies />}
    </>
  );
}
