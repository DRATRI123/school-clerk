"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, CheckCircle2, IndianRupee, Landmark, Pencil, Plus } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { useForm } from "react-hook-form";

import { ServiceEventAttachments } from "@/components/files";
import { OfflineBanner, SyncBadge } from "@/components/offline";
import { errorText, useToast } from "@/components/providers";
import { useWorkflowRecords, WorkflowStatus } from "@/components/workflow-status";
import { Badge, Button, Card, CardHeader, Dialog, Empty, Field, Input, PageHeader, Select, Spinner, Tabs, Textarea } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { EMPLOYEE_SECTIONS, SERVICE_EVENT_TYPES, fmtDate, fmtMoney } from "@/lib/employee-fields";
import { useI18n } from "@/lib/i18n";
import { withFallback } from "@/lib/offline";
import { employeeQuery, serviceBookFallback } from "@/lib/offline/queries";
import { useSession } from "@/lib/session";

type Tab = "profile" | "service" | "history";

function Profile({ emp }: { emp: any }) {
  const { t, lang } = useI18n();
  return (
    <div className="flex flex-col gap-6">
      {EMPLOYEE_SECTIONS.map((s) => (
        <Card key={s.id}>
          <CardHeader title={t(s.titleKey)} />
          <dl className="grid gap-x-6 gap-y-4 p-5 sm:grid-cols-2 lg:grid-cols-3">
            {s.fields.map((f) => {
              let v = emp[f.key];
              if (f.type === "date") v = fmtDate(v);
              else if (f.key === "basic_pay" || f.key === "grade_pay") v = v ? `₹ ${fmtMoney(v)}` : "";
              else if (f.options) {
                const o = f.options.find((x) => x.value === v);
                v = o ? (lang === "gu" ? o.gu : o.en) : v;
              }
              return (
                <div key={f.key}>
                  <dt className="text-xs text-muted">{lang === "gu" ? f.gu : f.en}</dt>
                  <dd className="mt-0.5 font-medium tabular">{v || "—"}</dd>
                </div>
              );
            })}
          </dl>
        </Card>
      ))}
    </div>
  );
}

type FixationPreview = {
  ok: boolean;
  reason: string | null;
  level_before: string | null;
  pay_before: string | null;
  notional_pay: string | null;
  level_after: string | null;
  cell_after: number | null;
  pay_after: string | null;
  levels: string[];
  notice_en: string;
  notice_gu: string;
};

function FixationDialog({ emp, onClose }: { emp: any; onClose: () => void }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const [f, setF] = useState({ new_level: "", effective_date: "", event_type: "promotion", order_number: "" });
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF((x) => ({ ...x, [k]: e.target.value }));
  const ready = !!(f.new_level && f.effective_date);
  const body = { employee_id: emp.id, new_level: f.new_level, effective_date: f.effective_date };
  const preview = useQuery<FixationPreview>({
    queryKey: ["fixation-preview", emp.id, f.new_level, f.effective_date],
    queryFn: () => api("/salary/fixation/preview", { method: "POST", body }),
    enabled: ready,
    retry: false,
  });
  const levels = useQuery<FixationPreview>({
    queryKey: ["fixation-levels", emp.id],
    queryFn: () => api("/salary/fixation/preview", { method: "POST", body: { employee_id: emp.id, new_level: emp.pay_level || "1", effective_date: new Date().toISOString().slice(0, 10) } }),
    retry: false,
  });
  const create = useMutation({
    mutationFn: () => api("/salary/fixation", { method: "POST", body: { ...body, event_type: f.event_type, order_number: f.order_number || null } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["service-book", emp.id] });
      toast(t("saved"));
      onClose();
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  const pv = preview.data;
  return (
    <Dialog open onClose={onClose} title={t("payFixation")}>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={t("newLevel")}>
          <Select value={f.new_level} onChange={set("new_level")} data-testid="fixation-level">
            <option value="">—</option>
            {(levels.data?.levels ?? []).map((l) => (
              <option key={l} value={l}>
                {l}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={lang === "gu" ? "અમલ તારીખ" : "Effective date"}>
          <Input type="date" value={f.effective_date} onChange={set("effective_date")} />
        </Field>
        <Field label={lang === "gu" ? "પ્રકાર" : "Type"}>
          <Select value={f.event_type} onChange={set("event_type")}>
            {SERVICE_EVENT_TYPES.filter((x) => x.value === "promotion" || x.value === "pay_fixation").map((x) => (
              <option key={x.value} value={x.value}>
                {lang === "gu" ? x.gu : x.en}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={lang === "gu" ? "હુકમ નંબર" : "Order number"}>
          <Input value={f.order_number} onChange={set("order_number")} />
        </Field>
        {preview.error && <div className="text-sm text-danger sm:col-span-2">{errorText(preview.error)}</div>}
        {pv && (
          <div className="sm:col-span-2 flex flex-col gap-2 text-sm">
            {pv.ok ? (
              <dl className="grid grid-cols-2 gap-2">
                <dt className="text-muted">{t("payBefore")}</dt>
                <dd className="tabular">
                  L{pv.level_before} · ₹ {fmtMoney(pv.pay_before)}
                </dd>
                <dt className="text-muted">{t("notionalPay")}</dt>
                <dd className="tabular">₹ {fmtMoney(pv.notional_pay)}</dd>
                <dt className="text-muted">{t("payAfter")}</dt>
                <dd className="font-semibold tabular">
                  L{pv.level_after} · ₹ {fmtMoney(pv.pay_after)}
                </dd>
              </dl>
            ) : (
              <Badge tone="warning">{pv.reason}</Badge>
            )}
            <p className="text-xs text-muted">{lang === "gu" ? pv.notice_gu : pv.notice_en}</p>
          </div>
        )}
        <div className="flex gap-2 sm:col-span-2">
          <Button onClick={() => create.mutate()} disabled={!pv?.ok || create.isPending} data-testid="create-fixation">
            {t("enterInServiceBook")}
          </Button>
          <Button variant="secondary" onClick={onClose}>
            {t("cancel")}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

const PAY_EVENTS = ["increment", "promotion", "pay_fixation"];

function ApplyToMaster({ ev, emp }: { ev: any; emp: any }) {
  const { t } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const apply = useMutation({
    mutationFn: async () => {
      if (!confirm(t("applyToMasterConfirm"))) return null;
      const url = `/salary/service-events/${ev.id}/apply-to-master`;
      try {
        return await api(url, { method: "POST", body: { expected_employee_version: emp.version } });
      } catch (e) {
        if (e instanceof ApiError && e.code === "pay_changed") {
          const reason = prompt(t("payChangedConfirm"));
          if (!reason || reason.trim().length < 5) return null;
          return api(url, { method: "POST", body: { expected_employee_version: emp.version, confirm_mismatch: true, reason: reason.trim() } });
        }
        throw e;
      }
    },
    onSuccess: (r) => {
      if (!r) return;
      qc.invalidateQueries({ queryKey: ["service-book", emp.id] });
      qc.invalidateQueries({ queryKey: ["employee", emp.id] });
      toast(t("saved"));
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <Button size="sm" variant="ghost" onClick={() => apply.mutate()} disabled={apply.isPending} data-testid="apply-to-master">
      <IndianRupee size={14} /> {t("applyToMaster")}
    </Button>
  );
}

function ServiceBook({ emp }: { emp: any }) {
  const { t, lang } = useI18n();
  const { can, session, workspace } = useSession();
  const toast = useToast();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [fixOpen, setFixOpen] = useState(false);
  const book = useQuery({
    queryKey: ["service-book", emp.id],
    queryFn: () => withFallback(() => api(`/data/employees/${emp.id}/service-book`), serviceBookFallback(emp.id)),
  });
  const wf = useWorkflowRecords("service_event");
  const form = useForm<Record<string, string>>({ defaultValues: { event_type: "increment" } });
  const typeLabel = (v: string) => {
    const x = SERVICE_EVENT_TYPES.find((e) => e.value === v);
    return x ? (lang === "gu" ? x.gu : x.en) : v;
  };

  const add = useMutation({
    mutationFn: (v: Record<string, string>) =>
      api("/data/service-events", {
        method: "POST",
        body: {
          id: crypto.randomUUID(),
          fields: {
            employee_id: emp.id,
            event_type: v.event_type,
            effective_date: v.effective_date,
            order_number: v.order_number || null,
            order_date: v.order_date || null,
            issuing_authority: v.issuing_authority || null,
            remarks: v.remarks || null,
            details: v.pay_after ? { pay_after: v.pay_after } : {},
            entered_by: session?.user_id,
            status: "submitted",
          },
        },
      }),
    onSuccess: () => {
      setOpen(false);
      form.reset({ event_type: "increment" });
      qc.invalidateQueries({ queryKey: ["service-book", emp.id] });
      qc.invalidateQueries({ queryKey: ["workflow-records", "service_event"] });
      toast(t("saved"));
    },
    onError: (e) => toast(errorText(e), "danger"),
  });

  const approve = useMutation({
    mutationFn: (id: string) => api(`/data/service-events/${id}/approve`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["service-book", emp.id] }),
    onError: (e) => toast(errorText(e), "danger"),
  });

  const events = book.data?.data.events ?? [];
  return (
    <Card>
      <CardHeader
        title={t("serviceBook")}
        actions={
          <div className="flex gap-2">
            {can("salary.write") && can("service.write") && (
              <Button size="sm" variant="secondary" onClick={() => setFixOpen(true)} data-testid="open-fixation">
                <IndianRupee size={14} /> {t("payFixation")}
              </Button>
            )}
            {can("service.write") && (
              <Button size="sm" onClick={() => setOpen(true)}>
                <Plus size={14} /> {t("addEvent")}
              </Button>
            )}
          </div>
        }
      />
      {book.isLoading ? (
        <Empty>
          <Spinner />
        </Empty>
      ) : events.length === 0 ? (
        <Empty>{t("noData")}</Empty>
      ) : (
        <ol className="relative m-5 border-l-2 border-border">
          {events.map((ev: any) => (
            <li key={ev.id} className="mb-6 ml-6 last:mb-0">
              <span className="absolute -left-[7px] mt-1.5 h-3 w-3 rounded-full border-2 border-surface bg-primary" />
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium tabular">{fmtDate(ev.effective_date)}</span>
                <span className="font-semibold">{typeLabel(ev.event_type)}</span>
                {ev.status === "approved" ? (
                  <Badge tone="success">{t("approved")}</Badge>
                ) : (
                  <Badge tone="warning">{ev.status}</Badge>
                )}
                <SyncBadge row={ev} />
                <WorkflowStatus entity="service_event" recordId={ev.id} info={wf.records[ev.id]} required={wf.required} pending={ev.status === "submitted" || ev.status === "draft"} />
                {ev.status !== "approved" && !wf.required && can("service.approve") && (ev.entered_by !== session?.user_id || ["owner", "headmaster"].includes(workspace?.role ?? "")) && (
                  <Button size="sm" variant="ghost" onClick={() => approve.mutate(ev.id)}>
                    <CheckCircle2 size={14} /> {t("approve")}
                  </Button>
                )}
                {ev.status === "approved" && PAY_EVENTS.includes(ev.event_type) && ev.details?.pay_after && (
                  ev.details?.applied_to_master ? (
                    <Badge tone="info">{t("appliedToMaster")}</Badge>
                  ) : (
                    can("employee.financial.write") && <ApplyToMaster ev={ev} emp={emp} />
                  )
                )}
              </div>
              <div className="mt-1 text-sm text-muted">
                {[ev.order_number && `${lang === "gu" ? "હુકમ" : "Order"}: ${ev.order_number}`, ev.order_date && fmtDate(ev.order_date), ev.issuing_authority]
                  .filter(Boolean)
                  .join(" · ")}
              </div>
              {ev.details?.pay_after && <div className="text-sm">₹ {fmtMoney(ev.details.pay_after)}</div>}
              {ev.remarks && <p className="mt-1 text-sm">{ev.remarks}</p>}
              <ServiceEventAttachments eventId={ev.id} />
            </li>
          ))}
        </ol>
      )}
      {fixOpen && <FixationDialog emp={emp} onClose={() => setFixOpen(false)} />}
      <Dialog open={open} onClose={() => setOpen(false)} title={t("addEvent")}>
        <form onSubmit={form.handleSubmit((v) => add.mutate(v))} className="grid gap-4 sm:grid-cols-2">
          <Field label={lang === "gu" ? "પ્રકાર" : "Type"}>
            <Select {...form.register("event_type")}>
              {SERVICE_EVENT_TYPES.map((e) => (
                <option key={e.value} value={e.value}>
                  {lang === "gu" ? e.gu : e.en}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={lang === "gu" ? "અમલ તારીખ" : "Effective date"}>
            <Input type="date" required {...form.register("effective_date", { required: true })} />
          </Field>
          <Field label={lang === "gu" ? "હુકમ નંબર" : "Order number"}>
            <Input {...form.register("order_number")} />
          </Field>
          <Field label={lang === "gu" ? "હુકમ તારીખ" : "Order date"}>
            <Input type="date" {...form.register("order_date")} />
          </Field>
          <Field label={lang === "gu" ? "હુકમ કરનાર અધિકારી" : "Issuing authority"} className="sm:col-span-2">
            <Input {...form.register("issuing_authority")} />
          </Field>
          <Field label={lang === "gu" ? "નવો પગાર (₹)" : "Pay after (₹)"}>
            <Input inputMode="decimal" {...form.register("pay_after")} />
          </Field>
          <Field label={lang === "gu" ? "નોંધ" : "Remarks"} className="sm:col-span-2">
            <Textarea rows={2} {...form.register("remarks")} />
          </Field>
          <div className="flex gap-2 sm:col-span-2">
            <Button type="submit" disabled={add.isPending}>
              {t("save")}
            </Button>
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              {t("cancel")}
            </Button>
          </div>
        </form>
      </Dialog>
    </Card>
  );
}

function History({ emp }: { emp: any }) {
  const { t } = useI18n();
  const hist = useQuery({ queryKey: ["history", emp.id, emp.version], queryFn: () => api(`/data/employees/${emp.id}/history`) });
  return (
    <Card>
      <CardHeader title={t("history")} />
      {hist.isError && <Empty>{errorText(hist.error)}</Empty>}
      <ul className="divide-y divide-border">
        {(hist.data ?? [])
          .slice()
          .reverse()
          .map((h: any) => (
            <li key={`${h.version}-${h.created_at}`} className="flex flex-wrap items-center gap-3 px-5 py-3 text-sm">
              <Badge tone="info">
                {t("version")} {h.version}
              </Badge>
              <span className="tabular text-muted">{new Date(h.created_at).toLocaleString("en-IN")}</span>
              <Badge>{h.source}</Badge>
              <span>{h.changed_fields.join(", ")}</span>
            </li>
          ))}
      </ul>
    </Card>
  );
}

function PensionButton({ id }: { id: string }) {
  const { t } = useI18n();
  const toast = useToast();
  const router = useRouter();
  const cases = useQuery<{ id: string }[]>({ queryKey: ["pension-cases", id], queryFn: () => api("/pension/cases", { query: { employee_id: id } }) });
  const start = useMutation({
    mutationFn: () => api("/pension/cases", { method: "POST", body: { employee_id: id } }),
    onSuccess: (c) => router.push(`/pension/case/?id=${c.id}`),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const existing = cases.data?.[0];
  if (existing)
    return (
      <Link href={`/pension/case/?id=${existing.id}`}>
        <Button variant="secondary">
          <Landmark size={14} /> {t("pension")}
        </Button>
      </Link>
    );
  return (
    <Button variant="secondary" onClick={() => start.mutate()} disabled={start.isPending || cases.isLoading}>
      <Landmark size={14} /> {t("startCase")}
    </Button>
  );
}

function EmployeeView() {
  const id = useSearchParams().get("id")!;
  const { t, lang } = useI18n();
  const { can } = useSession();
  const [tab, setTab] = useState<Tab>("profile");
  const emp = useQuery(employeeQuery(id));
  if (emp.isLoading) return <Spinner />;
  if (emp.isError) return <p className="text-danger">{errorText(emp.error)}</p>;
  const e = emp.data!.data;
  return (
    <>
      <OfflineBanner at={emp.data!.offlineAt} />
      <PageHeader
        title={(lang === "gu" ? e.name_gu : e.name_en) || e.name_en}
        sub={[lang === "gu" ? e.name_en : e.name_gu, e.employee_code, e.designation].filter(Boolean).join(" · ")}
        actions={
          <>
            {can("leave.read") && (
              <Link href={`/leave/employee/?id=${id}`}>
                <Button variant="secondary">
                  <CalendarDays size={14} /> {t("leaveAccount")}
                </Button>
              </Link>
            )}
            {can("salary.read") && (
              <Link href={`/salary/employee/?id=${id}`}>
                <Button variant="secondary">
                  <IndianRupee size={14} /> {t("annualStatement")}
                </Button>
              </Link>
            )}
            {can("salary.read") && (
              <Link href={`/salary/tax/?id=${id}`}>
                <Button variant="secondary">
                  <IndianRupee size={14} /> {t("incomeTax")}
                </Button>
              </Link>
            )}
            {can("pension.write") && <PensionButton id={id} />}
            {can("employee.write") && (
              <Link href={`/employees/edit/?id=${id}`}>
                <Button variant="secondary">
                  <Pencil size={14} /> {t("edit")}
                </Button>
              </Link>
            )}
          </>
        }
      />
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[
          { id: "profile", label: t("profile") },
          { id: "service", label: t("serviceBook") },
          { id: "history", label: t("history") },
        ]}
      />
      {e._sync && e._sync !== "synced" && (
        <div className="mb-4">
          <SyncBadge row={e} /> {e._error && <span className="text-sm text-danger">{e._error}</span>}
        </div>
      )}
      {tab === "profile" && <Profile emp={e} />}
      {tab === "service" && <ServiceBook emp={e} />}
      {tab === "history" && <History emp={e} />}
    </>
  );
}

export default function Page() {
  return (
    <Suspense>
      <EmployeeView />
    </Suspense>
  );
}
