"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, CardHeader, Empty, Field, Input, PageHeader, Select, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import {
  downloadInvoice,
  inr,
  payWithRazorpay,
  type CheckoutResult,
  type Invoice,
  type Payment,
  type Profile,
  type Quote,
  type Summary,
} from "@/lib/billing";
import { useI18n, type Key } from "@/lib/i18n";
import { useSession } from "@/lib/session";

const fmtDate = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleDateString("en-IN") : "—");
const stateTone = (s: string) => (s === "active" ? "success" : s === "trial" ? "info" : "danger");

function Overview({ s }: { s: Summary }) {
  const { t, lang } = useI18n();
  const sub = s.subscription;
  const planName = (lang === "gu" ? sub.plan_name_gu : sub.plan_name_en) || sub.plan_name_en || sub.plan_key || "—";
  const keys = Array.from(new Set([...Object.keys(s.limits), ...Object.keys(s.usage)]));
  return (
    <Card>
      <CardHeader title={t("billPlan")} />
      <div className="flex flex-col gap-3 p-5 text-sm">
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-lg font-semibold">{planName}</span>
          <Badge tone={stateTone(sub.state)}>{t(`billState${sub.state}` as Key)}</Badge>
          {sub.billing_cycle && <span className="text-muted">{t(sub.billing_cycle === "monthly" ? "billMonthly" : "billYearly")}</span>}
        </div>
        <div>
          {t("billPaidTill")}: <b>{fmtDate(sub.current_period_end)}</b>
          {sub.days_left !== null && sub.days_left >= 0 && (
            <span className="text-muted">
              {" "}
              · {sub.days_left} {t("billDaysLeft")}
            </span>
          )}
        </div>
        {sub.credit_inr !== "0.00" && (
          <div>
            {t("billCreditBalance")}: {inr(sub.credit_inr)}
          </div>
        )}
        {!sub.writes_allowed && <Alert tone="danger">{sub.suspended_reason ? `${t("billStatesuspended")}: ${sub.suspended_reason}` : t("billReadOnly")}</Alert>}
        <h3 className="mt-2 font-medium">{t("billUsage")}</h3>
        <table className="w-full text-sm">
          <tbody>
            {keys.map((k) => {
              const limit = s.limits[k];
              const used = s.usage[k];
              const over = limit !== undefined && limit >= 0 && used !== undefined && used >= limit;
              return (
                <tr key={k} className="border-t border-border">
                  <td className="py-1 capitalize">{k}</td>
                  <td className={over ? "py-1 text-right text-danger" : "py-1 text-right"}>
                    {used ?? "—"} / {limit === undefined ? "—" : limit < 0 ? t("billUnlimited") : limit}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p className="text-xs text-muted">{s.usage_scope_note}</p>
      </div>
    </Card>
  );
}

function ManualPayment({ planKey, cycle, instructions, onDone }: { planKey: string; cycle: string; instructions: string; onDone: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const [method, setMethod] = useState("bank_transfer");
  const [reference, setReference] = useState("");
  const [paidOn, setPaidOn] = useState("");
  const submit = useMutation({
    mutationFn: () =>
      api("/billing/manual-payments", { method: "POST", body: { plan_key: planKey, billing_cycle: cycle, method, reference, paid_on: paidOn } }),
    onSuccess: () => {
      setReference("");
      toast(t("billSubmitted"));
      onDone();
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <div className="flex flex-col gap-2 border-t border-border pt-3">
      <h3 className="font-medium">{t("billManualTitle")}</h3>
      <p className="whitespace-pre-line text-muted">{instructions}</p>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          submit.mutate();
        }}
      >
        <Field label={t("billMethod")} className="w-40">
          <Select value={method} onChange={(e) => setMethod(e.target.value)}>
            {["bank_transfer", "cheque", "upi"].map((m) => (
              <option key={m} value={m}>
                {t(`billMethod${m}` as Key)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("billReference")} className="min-w-48 flex-1">
          <Input required minLength={3} value={reference} onChange={(e) => setReference(e.target.value)} />
        </Field>
        <Field label={t("billPaidOn")} className="w-44">
          <Input type="date" required value={paidOn} onChange={(e) => setPaidOn(e.target.value)} />
        </Field>
        <Button type="submit" variant="secondary" disabled={submit.isPending}>
          {t("billSubmitReference")}
        </Button>
      </form>
    </div>
  );
}

function Renew({ s, onChanged }: { s: Summary; onChanged: () => void }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const [planKey, setPlanKey] = useState(s.subscription.plan_key && s.subscription.plan_key !== "trial" ? s.subscription.plan_key : (s.plans[0]?.key ?? ""));
  const [cycle, setCycle] = useState(s.subscription.billing_cycle ?? "yearly");
  const quote = useQuery<Quote>({
    queryKey: ["billing-quote", planKey, cycle],
    queryFn: () => api("/billing/quote", { query: { plan_key: planKey, billing_cycle: cycle } }),
    enabled: !!planKey,
    retry: false,
  });
  const pay = useMutation({
    mutationFn: async () => {
      const co = await api<CheckoutResult>("/billing/checkout", { method: "POST", body: { plan_key: planKey, billing_cycle: cycle } });
      if (co.status === "paid") return "paid";
      // Razorpay's success callback is only a claim: the server verifies the signature and the payment.
      const r = await payWithRazorpay(co.razorpay);
      const v = await api<{ status: string }>("/billing/razorpay/verify", { method: "POST", body: r });
      return v.status;
    },
    onSuccess: (status) => {
      toast(status === "paid" ? t("billPaid") : t("billPendingCapture"));
      onChanged();
    },
    onError: (e) => {
      if (e instanceof Error && e.message === "dismissed") return;
      toast(errorText(e), "danger");
    },
  });
  const q = quote.data;
  return (
    <Card>
      <CardHeader title={t("billChoosePlan")} />
      <div className="flex flex-col gap-3 p-5 text-sm">
        <div className="flex flex-wrap gap-2">
          <Field label={t("billPlan")} className="min-w-48 flex-1">
            <Select value={planKey} onChange={(e) => setPlanKey(e.target.value)}>
              {s.plans.map((p) => (
                <option key={p.key} value={p.key}>
                  {(lang === "gu" ? p.name_gu : p.name_en) || p.name_en} — {inr(cycle === "monthly" ? p.price_monthly_inr : p.price_yearly_inr)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t("billCycle")} className="w-40">
            <Select value={cycle} onChange={(e) => setCycle(e.target.value)}>
              <option value="yearly">{t("billYearly")}</option>
              <option value="monthly">{t("billMonthly")}</option>
            </Select>
          </Field>
        </div>
        {quote.error && <Alert tone="warning">{errorText(quote.error)}</Alert>}
        {q && (
          <table className="w-full">
            <tbody>
              <tr>
                <td>{t("billPrice")}</td>
                <td className="text-right">{inr(q.price)}</td>
              </tr>
              {q.credit_applied !== "0.00" && (
                <tr>
                  <td>{t("billCredit")}</td>
                  <td className="text-right">-{inr(q.credit_applied)}</td>
                </tr>
              )}
              <tr className="border-t border-border">
                <td>{t("billTaxable")}</td>
                <td className="text-right">{inr(q.taxable_value)}</td>
              </tr>
              {q.intra_state ? (
                <>
                  <tr>
                    <td>CGST @ {q.cgst_rate}%</td>
                    <td className="text-right">{inr(q.cgst)}</td>
                  </tr>
                  <tr>
                    <td>SGST @ {q.sgst_rate}%</td>
                    <td className="text-right">{inr(q.sgst)}</td>
                  </tr>
                </>
              ) : (
                <tr>
                  <td>IGST @ {q.igst_rate}%</td>
                  <td className="text-right">{inr(q.igst)}</td>
                </tr>
              )}
              <tr className="border-t border-border font-semibold">
                <td>{t("total")}</td>
                <td className="text-right">{inr(q.total)}</td>
              </tr>
              <tr className="text-muted">
                <td>{t("billPeriod")}</td>
                <td className="text-right">
                  {fmtDate(q.period_start)} – {fmtDate(q.period_end)}
                </td>
              </tr>
            </tbody>
          </table>
        )}
        {s.payment.provider === "razorpay" && (
          <Button className="self-start" disabled={!q || pay.isPending} onClick={() => pay.mutate()}>
            {t("billPayNow")}
          </Button>
        )}
        {q && <ManualPayment planKey={planKey} cycle={cycle} instructions={s.payment.manual_instructions} onDone={onChanged} />}
        <p className="text-xs text-muted">{lang === "gu" ? s.notice_gu : s.notice_en}</p>
      </div>
    </Card>
  );
}

function BillingProfile() {
  const { t } = useI18n();
  const toast = useToast();
  const data = useQuery<{ profile: Profile | null; state_codes: Record<string, string> }>({
    queryKey: ["billing-profile"],
    queryFn: () => api("/billing/profile"),
  });
  const [edit, setEdit] = useState<Profile | null>(null);
  const form: Profile = edit ?? data.data?.profile ?? { legal_name: "", gstin: "", state_code: "24", address: "", email: "" };
  const set = (k: keyof Profile, v: string) => setEdit({ ...form, [k]: v });
  const save = useMutation({
    mutationFn: () => api("/billing/profile", { method: "PUT", body: { ...form, gstin: form.gstin || null, address: form.address || null, email: form.email || null } }),
    onSuccess: () => {
      setEdit(null);
      data.refetch();
      toast(t("saved"));
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <Card>
      <CardHeader title={t("billProfile")} />
      <form
        className="grid gap-3 p-5 text-sm sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <Field label={t("billLegalName")}>
          <Input required minLength={2} value={form.legal_name} onChange={(e) => set("legal_name", e.target.value)} />
        </Field>
        <Field label={t("billGstin")}>
          <Input maxLength={15} value={form.gstin ?? ""} onChange={(e) => set("gstin", e.target.value.toUpperCase())} />
        </Field>
        <Field label={t("billState")}>
          <Select value={form.state_code} onChange={(e) => set("state_code", e.target.value)}>
            {Object.entries(data.data?.state_codes ?? { "24": "Gujarat" }).map(([code, name]) => (
              <option key={code} value={code}>
                {code} — {name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Email">
          <Input type="email" value={form.email ?? ""} onChange={(e) => set("email", e.target.value)} />
        </Field>
        <Field label={t("billAddress")} className="sm:col-span-2">
          <Textarea rows={2} value={form.address ?? ""} onChange={(e) => set("address", e.target.value)} />
        </Field>
        <Button type="submit" className="self-start" disabled={save.isPending || !edit}>
          {t("save")}
        </Button>
      </form>
    </Card>
  );
}

function History() {
  const { t } = useI18n();
  const toast = useToast();
  const invoices = useQuery<Invoice[]>({ queryKey: ["billing-invoices"], queryFn: () => api("/billing/invoices") });
  const payments = useQuery<Payment[]>({ queryKey: ["billing-payments"], queryFn: () => api("/billing/payments") });
  return (
    <>
      <Card>
        <CardHeader title={t("billInvoices")} />
        {!invoices.data?.length ? (
          <Empty>{t("noData")}</Empty>
        ) : (
          <ul className="divide-y divide-border">
            {invoices.data.map((i) => (
              <li key={i.id} className="flex flex-wrap items-center justify-between gap-2 px-5 py-2 text-sm">
                <span>
                  <b>{i.number}</b> <span className="text-muted">· {fmtDate(i.issue_date)} · {i.plan_name}</span>{" "}
                  <Badge tone={i.doc_type === "credit_note" ? "warning" : "neutral"}>{t(i.doc_type === "credit_note" ? "billCreditNote" : "billInvoice")}</Badge>{" "}
                  {i.status === "cancelled" && <Badge tone="danger">{t("cancelled")}</Badge>}
                </span>
                <span className="flex items-center gap-3">
                  {inr(i.total)}
                  <Button size="sm" variant="secondary" onClick={() => downloadInvoice(i).catch((e) => toast(errorText(e), "danger"))}>
                    {t("download")}
                  </Button>
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card>
        <CardHeader title={t("billPayments")} />
        {!payments.data?.length ? (
          <Empty>{t("noData")}</Empty>
        ) : (
          <ul className="divide-y divide-border">
            {payments.data.map((p) => (
              <li key={p.id} className="flex items-center justify-between px-5 py-2 text-sm">
                <span>
                  {fmtDate(p.created_at)} · {p.plan_key} · {p.provider}
                  {p.reference ? ` · ${p.reference}` : ""}
                </span>
                <span className="flex items-center gap-2">
                  {inr(p.amount_inr)}
                  <Badge tone={p.status === "paid" ? "success" : p.status === "pending" || p.status === "created" ? "warning" : "danger"}>{p.status}</Badge>
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}

export default function BillingPage() {
  const { t } = useI18n();
  const { can } = useSession();
  const qc = useQueryClient();
  const summary = useQuery<Summary>({ queryKey: ["billing-summary"], queryFn: () => api("/billing/summary"), enabled: can("billing.manage") });
  const refresh = () => {
    for (const k of ["billing-summary", "billing-invoices", "billing-payments", "billing-quote"]) qc.invalidateQueries({ queryKey: [k] });
  };
  if (!can("billing.manage")) {
    return (
      <>
        <PageHeader title={t("billing")} />
        <Alert tone="warning">Permission required: billing.manage</Alert>
      </>
    );
  }
  return (
    <>
      <PageHeader title={t("billing")} />
      {summary.error && <Alert tone="danger">{errorText(summary.error)}</Alert>}
      {summary.data && (
        <div className="grid gap-6 lg:grid-cols-2">
          <Overview s={summary.data} />
          <Renew s={summary.data} onChanged={refresh} />
          <BillingProfile />
          <History />
        </div>
      )}
    </>
  );
}
