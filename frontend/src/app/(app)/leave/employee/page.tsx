"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Plus } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { useWorkflowRecords, WorkflowStatus } from "@/components/workflow-status";
import { Alert, Badge, Button, Card, CardHeader, Dialog, Empty, Field, Input, PageHeader, Select, Spinner, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { useI18n } from "@/lib/i18n";
import { type LeaveApp, type LeaveType, STATUS_TONE, typeLabel } from "@/lib/leave";
import { useSession } from "@/lib/session";

type Account = {
  as_of: string;
  service_start: string | null;
  policy: { name_en: string; name_gu: string | null; version: number };
  types: LeaveType[];
  applications: LeaveApp[];
  adjustments: { id: string; leave_type: string; kind: string; on_date: string; days: string; reason: string }[];
  notice_en: string;
  notice_gu: string;
};

function LeaveAccount() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const { can } = useSession();
  const id = useSearchParams().get("id");
  const emp = useQuery({ queryKey: ["employee", id], queryFn: () => api(`/data/employees/${id}`), enabled: !!id });
  const acc = useQuery<Account>({ queryKey: ["leave-employee", id], queryFn: () => api(`/leave/employees/${id}`), enabled: !!id });
  const [openLedger, setOpenLedger] = useState<string | null>(null);
  const [applyOpen, setApplyOpen] = useState(false);
  const [adjOpen, setAdjOpen] = useState(false);
  const [form, setForm] = useState({ leave_type: "el", from_date: "", to_date: "", days: "", reason: "", order_number: "" });
  const [adj, setAdj] = useState({ leave_type: "el", kind: "opening", on_date: "", days: "", reason: "" });
  const [cancelling, setCancelling] = useState<LeaveApp | null>(null);
  const [note, setNote] = useState("");
  const wf = useWorkflowRecords("leave_application");

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["workflow-records"] });
    qc.invalidateQueries({ queryKey: ["leave-employee", id] });
    qc.invalidateQueries({ queryKey: ["leave-apps"] });
    qc.invalidateQueries({ queryKey: ["service-book", id] });
  };
  const apply = useMutation({
    mutationFn: () =>
      api("/leave/applications", {
        method: "POST",
        body: { ...form, employee_id: id, days: form.days || undefined, reason: form.reason || undefined, order_number: form.order_number || undefined },
      }),
    onSuccess: () => (refresh(), setApplyOpen(false), toast(t("saved"))),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const approve = useMutation({
    mutationFn: (appId: string) => api(`/leave/applications/${appId}/approve`, { method: "POST", body: {} }),
    onSuccess: () => (refresh(), toast(t("approved"))),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const cancel = useMutation({
    mutationFn: () => api(`/leave/applications/${cancelling!.id}/cancel`, { method: "POST", body: { note } }),
    onSuccess: () => (refresh(), setCancelling(null), setNote("")),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const addAdj = useMutation({
    mutationFn: () => api("/leave/adjustments", { method: "POST", body: { ...adj, employee_id: id } }),
    onSuccess: () => (refresh(), setAdjOpen(false), toast(t("saved"))),
    onError: (e) => toast(errorText(e), "danger"),
  });

  if (acc.error) return <Alert tone="warning">{errorText(acc.error)}</Alert>;
  if (!acc.data || !emp.data) return <Spinner />;
  const a = acc.data;
  const e = emp.data;
  const lbl = (x: LeaveType) => (lang === "gu" ? x.label_gu || x.label_en : x.label_en);
  const balanceTypes = a.types.filter((x) => x.keeps_balance);

  return (
    <>
      <PageHeader
        title={`${t("leaveAccount")} · ${(lang === "gu" ? e.name_gu : e.name_en) || e.name_en || e.name_gu}`}
        sub={`${lang === "gu" ? a.policy.name_gu || a.policy.name_en : a.policy.name_en} · ${t("asOf")} ${fmtDate(a.as_of)}${a.service_start ? ` · ${fmtDate(a.service_start)} →` : ""}`}
        actions={
          <>
            <Link href={`/employees/view/?id=${id}`}>
              <Button variant="secondary">{t("serviceBook")}</Button>
            </Link>
            {can("leave.write") && (
              <>
                <Button variant="secondary" onClick={() => setAdjOpen(true)}>
                  {t("openingBalance")}
                </Button>
                <Button onClick={() => setApplyOpen(true)} data-testid="apply-leave">
                  <Plus size={16} /> {t("applyLeave")}
                </Button>
              </>
            )}
          </>
        }
      />
      <Alert>{lang === "gu" ? a.notice_gu : a.notice_en}</Alert>

      <div className="my-6 grid grid-cols-2 gap-3 md:grid-cols-4">
        {balanceTypes.map((x) => (
          <Card key={x.key} className="p-4">
            <div className="text-xs text-muted">{lbl(x)}</div>
            <div className="mt-1 text-2xl font-semibold tabular" data-testid={`balance-${x.key}`}>
              {x.balance}
            </div>
          </Card>
        ))}
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <CardHeader title={t("leaveApplications")} />
          {!a.applications.length ? (
            <Empty>{t("noData")}</Empty>
          ) : (
            <table className="w-full text-sm">
              <tbody>
                {a.applications.map((x) => (
                  <tr key={x.id} className="border-t border-border first:border-0">
                    <td className="px-5 py-2">
                      {typeLabel(a.types, x.leave_type, lang)}
                      <div className="text-xs text-muted">{[x.order_number, x.reason, x.decision_note].filter(Boolean).join(" · ")}</div>
                    </td>
                    <td className="whitespace-nowrap px-2 tabular">
                      {fmtDate(x.from_date)} – {fmtDate(x.to_date)}
                    </td>
                    <td className="px-2 text-right tabular">{x.days}</td>
                    <td className="px-2">
                      <Badge tone={STATUS_TONE[x.status]}>{t(x.status)}</Badge>{" "}
                      <WorkflowStatus entity="leave_application" recordId={x.id} info={wf.records[x.id]} required={wf.required} pending={x.status === "submitted"} />
                    </td>
                    <td className="whitespace-nowrap px-5 text-right">
                      {x.status === "submitted" && can("leave.approve") && !wf.required && (
                        <Button size="sm" onClick={() => approve.mutate(x.id)} disabled={approve.isPending} data-testid="approve-leave">
                          {t("approve")}
                        </Button>
                      )}
                      {x.status === "approved" && can("leave.approve") && (
                        <Button size="sm" variant="ghost" onClick={() => setCancelling(x)}>
                          {t("cancelLeave")}
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>

        <Card>
          <CardHeader title={t("leaveRegister")} />
          {balanceTypes.map((x) => (
            <div key={x.key} className="border-t border-border first:border-0">
              <button
                type="button"
                className="flex w-full items-center justify-between px-5 py-2 text-left text-sm hover:bg-surface-2"
                onClick={() => setOpenLedger((o) => (o === x.key ? null : x.key))}
              >
                <span className="flex items-center gap-1">
                  {openLedger === x.key ? <ChevronDown size={14} /> : <ChevronRight size={14} />} {lbl(x)}
                </span>
                <span className="tabular font-semibold">{x.balance}</span>
              </button>
              {openLedger === x.key && (
                <table className="w-full text-xs">
                  <tbody>
                    {(x.ledger ?? []).map((r, i) => (
                      <tr key={i} className="border-t border-border/60">
                        <td className="px-5 py-1 tabular">{fmtDate(r.date)}</td>
                        <td className="px-2">{r.kind === "debit" ? t("availed") : r.kind === "credit" ? t("credited") : r.kind === "lapse" ? t("lapsed") : t(r.kind as "opening" | "adjustment")}</td>
                        <td className="px-2 text-muted">{r.note}</td>
                        <td className={`px-2 text-right tabular ${r.days.startsWith("-") ? "text-danger" : "text-success"}`}>{r.days}</td>
                        <td className="px-5 text-right tabular">{r.balance}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          ))}
        </Card>
      </div>

      <Dialog open={applyOpen} onClose={() => setApplyOpen(false)} title={t("applyLeave")}>
        <form
          className="grid grid-cols-2 gap-4"
          onSubmit={(ev) => {
            ev.preventDefault();
            apply.mutate();
          }}
        >
          <Field label={t("leaveType")} className="col-span-2">
            <Select value={form.leave_type} onChange={(ev) => setForm({ ...form, leave_type: ev.target.value })} data-testid="leave-type">
              {a.types.map((x) => (
                <option key={x.key} value={x.key}>
                  {lbl(x)}
                  {x.keeps_balance ? ` (${x.balance})` : ""}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t("fromDate")}>
            <Input type="date" required value={form.from_date} onChange={(ev) => setForm({ ...form, from_date: ev.target.value, to_date: form.to_date || ev.target.value })} data-testid="leave-from" />
          </Field>
          <Field label={t("toDate")}>
            <Input type="date" required value={form.to_date} onChange={(ev) => setForm({ ...form, to_date: ev.target.value })} data-testid="leave-to" />
          </Field>
          <Field label={t("days")} hint={lang === "gu" ? "ખાલી રાખો તો તારીખો પરથી ગણાશે" : "Leave empty to count from the dates"}>
            <Input type="number" step="0.5" min="0.5" value={form.days} onChange={(ev) => setForm({ ...form, days: ev.target.value })} />
          </Field>
          <Field label={t("orderNumber")}>
            <Input value={form.order_number} onChange={(ev) => setForm({ ...form, order_number: ev.target.value })} />
          </Field>
          <Field label={t("reason")} className="col-span-2">
            <Textarea rows={2} value={form.reason} onChange={(ev) => setForm({ ...form, reason: ev.target.value })} />
          </Field>
          <Button type="submit" className="col-span-2" disabled={apply.isPending} data-testid="submit-leave">
            {t("save")}
          </Button>
        </form>
      </Dialog>

      <Dialog open={adjOpen} onClose={() => setAdjOpen(false)} title={t("openingBalance")}>
        <form
          className="grid grid-cols-2 gap-4"
          onSubmit={(ev) => {
            ev.preventDefault();
            addAdj.mutate();
          }}
        >
          <Field label={t("leaveType")}>
            <Select value={adj.leave_type} onChange={(ev) => setAdj({ ...adj, leave_type: ev.target.value })}>
              {balanceTypes.map((x) => (
                <option key={x.key} value={x.key}>
                  {lbl(x)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t("adjustment")}>
            <Select value={adj.kind} onChange={(ev) => setAdj({ ...adj, kind: ev.target.value })}>
              <option value="opening">{t("opening")}</option>
              <option value="adjustment">{t("adjustment")} (±)</option>
            </Select>
          </Field>
          <Field label={t("asOf")}>
            <Input type="date" required value={adj.on_date} onChange={(ev) => setAdj({ ...adj, on_date: ev.target.value })} data-testid="adj-date" />
          </Field>
          <Field label={t("days")}>
            <Input type="number" step="0.5" required value={adj.days} onChange={(ev) => setAdj({ ...adj, days: ev.target.value })} data-testid="adj-days" />
          </Field>
          <Field label={t("reason")} className="col-span-2">
            <Input required minLength={3} value={adj.reason} onChange={(ev) => setAdj({ ...adj, reason: ev.target.value })} data-testid="adj-reason" />
          </Field>
          <Button type="submit" className="col-span-2" disabled={addAdj.isPending} data-testid="save-adj">
            {t("save")}
          </Button>
        </form>
      </Dialog>

      <Dialog open={!!cancelling} onClose={() => setCancelling(null)} title={t("cancelLeave")}>
        <div className="flex flex-col gap-4">
          <Field label={t("reason")}>
            <Textarea rows={2} value={note} onChange={(ev) => setNote(ev.target.value)} />
          </Field>
          <Button variant="danger" onClick={() => cancel.mutate()} disabled={note.trim().length < 3 || cancel.isPending}>
            {t("cancelLeave")}
          </Button>
        </div>
      </Dialog>
    </>
  );
}

export default function LeaveEmployeePage() {
  return (
    <Suspense fallback={<Spinner />}>
      <LeaveAccount />
    </Suspense>
  );
}
