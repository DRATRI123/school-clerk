"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { errorText } from "@/components/providers";
import { Alert, Badge, Card, Empty, PageHeader, Select, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { pick, useI18n } from "@/lib/i18n";
import { headLabel, type HeadMeta, money, monthName, RUN_TONE, type RunStatus } from "@/lib/salary";

type Statement = {
  employee: { id: string; name_gu: string | null; name_en: string | null; employee_code: string | null; designation: string | null };
  fy: string;
  heads: HeadMeta[];
  rows: ({ year: number; month: number; kind: string; status: RunStatus; line_id: string } & Record<string, string | number>)[];
  totals: Record<string, string>;
  notice_en: string;
  notice_gu: string;
};

const now = new Date();
const currentFy = now.getMonth() >= 3 ? now.getFullYear() : now.getFullYear() - 1;

function StatementView() {
  const { t, lang } = useI18n();
  const id = useSearchParams().get("id");
  const [fy, setFy] = useState(currentFy);
  const [all, setAll] = useState(false);
  const q = useQuery<Statement>({
    queryKey: ["salary-statement", id, fy, all],
    queryFn: () => api(`/salary/employees/${id}/statement`, { query: { fy, locked_only: !all } }),
    enabled: !!id,
  });
  if (q.error) return <Alert tone="danger">{errorText(q.error)}</Alert>;
  const s = q.data;
  const cols: { key: string; label: string; strong?: boolean }[] = s
    ? [
        ...s.heads.filter((h) => h.kind === "earning").map((h) => ({ key: h.key, label: headLabel(h, lang, true) })),
        { key: "gross", label: t("gross"), strong: true },
        ...s.heads.filter((h) => h.kind === "deduction").map((h) => ({ key: h.key, label: headLabel(h, lang, true) })),
        { key: "total_deductions", label: t("totalDeductions"), strong: true },
        { key: "net", label: t("netPay"), strong: true },
      ]
    : [];
  return (
    <>
      <PageHeader
        title={`${t("annualStatement")}${s ? ` — ${pick(s.employee, "name", lang)}` : ""}`}
        sub={s ? [s.employee.employee_code, s.employee.designation, `${t("financialYear")} ${s.fy}`].filter(Boolean).join(" · ") : undefined}
        actions={
          <>
            <Select value={fy} onChange={(e) => setFy(Number(e.target.value))} aria-label={t("financialYear")} className="w-36">
              {Array.from({ length: 8 }, (_, i) => currentFy - i).map((y) => (
                <option key={y} value={y}>
                  {y}-{String(y + 1).slice(2)}
                </option>
              ))}
            </Select>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> {t("draft")} / {t("checked")}
            </label>
          </>
        }
      />
      {!s ? (
        <Spinner />
      ) : (
        <div className="flex flex-col gap-4">
          <Card className="overflow-auto">
            {!s.rows.length ? (
              <Empty>{t("noData")}</Empty>
            ) : (
              <table className="w-full text-sm">
                <thead className="text-xs text-muted">
                  <tr>
                    <th className="px-4 py-2 text-left">{t("month")}</th>
                    {cols.map((c) => (
                      <th key={c.key} className="whitespace-nowrap px-2 text-right">
                        {c.label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {s.rows.map((r) => (
                    <tr key={r.line_id} className="border-t border-border">
                      <td className="whitespace-nowrap px-4 py-2">
                        <Link href={`/salary/slip/?id=${r.line_id}`} className="hover:underline">
                          {monthName(r.month, lang)} {r.year}
                        </Link>{" "}
                        {r.kind === "arrear" && <Badge tone="info">{t("arrearRun")}</Badge>} {r.status !== "locked" && <Badge tone={RUN_TONE[r.status]}>{t(r.status)}</Badge>}
                      </td>
                      {cols.map((c) => (
                        <td key={c.key} className={`whitespace-nowrap px-2 text-right tabular ${c.strong ? "font-medium" : ""}`}>
                          {money(r[c.key] as string)}
                        </td>
                      ))}
                    </tr>
                  ))}
                  <tr className="border-t-2 border-border font-semibold">
                    <td className="px-4 py-2">{t("total")}</td>
                    {cols.map((c) => (
                      <td key={c.key} className="whitespace-nowrap px-2 text-right tabular">
                        {money(s.totals[c.key])}
                      </td>
                    ))}
                  </tr>
                </tbody>
              </table>
            )}
          </Card>
          <Alert tone="warning">{lang === "gu" ? s.notice_gu : s.notice_en}</Alert>
        </div>
      )}
    </>
  );
}

export default function SalaryEmployeePage() {
  return (
    <Suspense fallback={<Spinner />}>
      <StatementView />
    </Suspense>
  );
}
