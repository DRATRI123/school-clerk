"use client";

import { useQuery } from "@tanstack/react-query";
import { Printer } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";

import { errorText } from "@/components/providers";
import { Alert, Button, Card, CardHeader, PageHeader, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { pick, useI18n } from "@/lib/i18n";
import { money, monthName } from "@/lib/salary";

type Item = { key: string; label_en: string; label_gu: string | null; amount: string | null; override?: { reason: string } | null };
type Slip = {
  run: { id: string; kind: string; year: number; month: number; status: string; period_from: string | null; period_to: string | null };
  school: { name_en: string; name_gu: string | null } | null;
  employee: Record<string, string | null>;
  values: Record<string, string>;
  earnings: Item[];
  deductions: Item[];
  employer: Item[];
  totals: { gross?: string; total_deductions?: string; net?: string; employer_total?: string };
  net_in_words: string | null;
  employee_id: string;
  notice_en: string;
  notice_gu: string;
};

function Items({ title, items, total }: { title: string; items: Item[]; total?: string }) {
  const { t, lang } = useI18n();
  return (
    <Card>
      <CardHeader title={title} />
      <table className="w-full text-sm">
        <tbody>
          {items.map((i) => (
            <tr key={i.key} className="border-t border-border">
              <td className="px-5 py-1.5">
                {pick(i, "label", lang)}
                {i.override && <span className="ml-1 text-xs text-primary" title={i.override.reason}>*</span>}
              </td>
              <td className="px-5 text-right tabular">{money(i.amount)}</td>
            </tr>
          ))}
          {total !== undefined && (
            <tr className="border-t-2 border-border font-semibold">
              <td className="px-5 py-2">{t("total")}</td>
              <td className="px-5 text-right tabular">{money(total)}</td>
            </tr>
          )}
        </tbody>
      </table>
    </Card>
  );
}

function SlipView() {
  const { t, lang } = useI18n();
  const id = useSearchParams().get("id");
  const q = useQuery<Slip>({ queryKey: ["salary-slip", id], queryFn: () => api(`/salary/lines/${id}/slip`), enabled: !!id });
  if (q.error) return <Alert tone="danger">{errorText(q.error)}</Alert>;
  const s = q.data;
  if (!s) return <Spinner />;
  const e = s.employee;
  return (
    <>
      <PageHeader
        title={`${t("paySlip")} — ${monthName(s.run.month, lang)} ${s.run.year}`}
        sub={[s.school ? pick(s.school, "name", lang) : "", s.run.kind === "arrear" && s.run.period_from ? `${t("arrearRun")} ${fmtDate(s.run.period_from)} – ${fmtDate(s.run.period_to)}` : "", t(s.run.status as "draft")]
          .filter(Boolean)
          .join(" · ")}
        actions={
          <>
            <Link href={`/salary/employee/?id=${s.employee_id}`}>
              <Button variant="secondary">{t("annualStatement")}</Button>
            </Link>
            <Link href={`/salary/run/?id=${s.run.id}`}>
              <Button variant="secondary">{t("back")}</Button>
            </Link>
            <Button variant="ghost" onClick={() => window.print()}>
              <Printer size={16} /> {t("print")}
            </Button>
          </>
        }
      />
      <div className="flex flex-col gap-4">
        <Card className="grid gap-2 p-5 text-sm sm:grid-cols-3">
          <div>
            <div className="text-xs text-muted">{t("employee")}</div>
            <div className="font-medium">{(lang === "gu" ? e.name_gu || e.name_en : e.name_en) ?? ""}</div>
            <div className="text-xs text-muted">{[e.employee_code, e.designation].filter(Boolean).join(" · ")}</div>
          </div>
          <div>
            <div className="text-xs text-muted">Level / {t("financial")}</div>
            <div>
              {e.pay_level} · ₹ {money(e.basic_pay)} · {e.pension_scheme}
            </div>
            <div className="text-xs text-muted">{[e.gpf_number && `GPF ${e.gpf_number}`, e.pran && `PRAN ${e.pran}`].filter(Boolean).join(" · ")}</div>
          </div>
          <div>
            <div className="text-xs text-muted">{t("netPay")}</div>
            <div className="text-2xl font-semibold tabular" data-testid="slip-net">
              ₹ {money(s.totals.net)}
            </div>
            {s.net_in_words && <div className="text-xs text-muted">{s.net_in_words}</div>}
          </div>
        </Card>
        <div className="grid gap-4 md:grid-cols-2">
          <Items title={t("earnings")} items={s.earnings} total={s.totals.gross} />
          <Items title={t("deductions")} items={s.deductions} total={s.totals.total_deductions} />
        </div>
        {s.employer.length > 0 && <Items title={t("employerContribution")} items={s.employer} />}
        <Alert tone="warning">{lang === "gu" ? s.notice_gu : s.notice_en}</Alert>
      </div>
    </>
  );
}

export default function SlipPage() {
  return (
    <Suspense fallback={<Spinner />}>
      <SlipView />
    </Suspense>
  );
}
