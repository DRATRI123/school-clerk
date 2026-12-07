"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { CalendarClock, FilePlus2, Upload } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, CardHeader, Empty, PageHeader, Select, Spinner, Tabs } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { pick, useI18n } from "@/lib/i18n";
import type { Pack } from "@/lib/pension";
import { useSession } from "@/lib/session";

type CalRow = {
  employee_id: string;
  employee_code: string | null;
  name_gu: string | null;
  name_en: string | null;
  designation: string | null;
  retirement_date: string;
  date_source: "record" | "rule_pack";
  case_id: string | null;
  case_status: string | null;
  missing_documents: number | null;
};
type Cal = { start: string; end: string; total: number; rule_pack: { name_en: string; name_gu: string | null } | null; months: { month: string; employees: CalRow[] }[] };
type CaseRow = {
  id: string;
  employee_name_gu: string | null;
  employee_name_en: string | null;
  employee_code: string | null;
  status: string;
  retirement_date: string | null;
  missing_documents: number;
  errors: number;
  updated_at: string;
};

const monthName = (ym: string, lang: string) =>
  new Date(`${ym}-01T00:00:00`).toLocaleDateString(lang === "gu" ? "gu-IN" : "en-IN", { month: "long", year: "numeric" });

function Calendar() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const router = useRouter();
  const { can } = useSession();
  const [months, setMonths] = useState(24);
  const cal = useQuery<Cal>({ queryKey: ["pension-calendar", months], queryFn: () => api("/pension/calendar", { query: { months } }) });
  const start = useMutation({
    mutationFn: (employee_id: string) => api("/pension/cases", { method: "POST", body: { employee_id } }),
    onSuccess: (c) => router.push(`/pension/case/?id=${c.id}`),
    onError: (e) => toast(errorText(e), "danger"),
  });
  if (cal.isLoading) return <Spinner />;
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="text-sm text-muted">
          {fmtDate(cal.data?.start)} – {fmtDate(cal.data?.end)} · {t("total")}: {cal.data?.total ?? 0}
          {cal.data?.rule_pack && ` · ${pick(cal.data.rule_pack, "name", lang)}`}
        </div>
        <Select value={months} onChange={(e) => setMonths(Number(e.target.value))} className="w-40">
          {[6, 12, 24, 36, 60].map((m) => (
            <option key={m} value={m}>
              {m} {lang === "gu" ? "માસ" : "months"}
            </option>
          ))}
        </Select>
      </div>
      {!cal.data?.rule_pack && <Alert tone="warning">{t("noApprovedPack")}</Alert>}
      {!cal.data?.months.length ? (
        <Card>
          <Empty>{t("noRetirements")}</Empty>
        </Card>
      ) : (
        cal.data.months.map((m) => (
          <Card key={m.month} data-testid="calendar-month">
            <CardHeader title={monthName(m.month, lang)} actions={<Badge tone="info">{m.employees.length}</Badge>} />
            <ul className="divide-y divide-border">
              {m.employees.map((e) => (
                <li key={e.employee_id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3 text-sm">
                  <div>
                    <Link href={`/employees/view/?id=${e.employee_id}`} className="font-medium hover:underline">
                      {(lang === "gu" ? e.name_gu || e.name_en : e.name_en || e.name_gu) ?? "—"}
                    </Link>
                    <div className="text-xs text-muted">
                      {[e.employee_code, e.designation].filter(Boolean).join(" · ")}
                    </div>
                  </div>
                  <div className="flex items-center gap-3">
                    <span className="tabular">
                      {fmtDate(e.retirement_date)}
                      {e.date_source === "rule_pack" && <span className="ml-1 text-xs text-muted">({t("fromRule")})</span>}
                    </span>
                    {e.case_id ? (
                      <>
                        <Badge tone={e.case_status === "verified" ? "success" : "warning"}>
                          {e.case_status === "verified" ? t("verified") : t("draft")}
                        </Badge>
                        {!!e.missing_documents && (
                          <Badge tone="danger">
                            {e.missing_documents} {t("missingDocs")}
                          </Badge>
                        )}
                        <Link href={`/pension/case/?id=${e.case_id}`}>
                          <Button size="sm" variant="secondary">
                            {t("openCase")}
                          </Button>
                        </Link>
                      </>
                    ) : (
                      can("pension.write") && (
                        <Button size="sm" onClick={() => start.mutate(e.employee_id)} disabled={start.isPending}>
                          <FilePlus2 size={14} /> {t("startCase")}
                        </Button>
                      )
                    )}
                  </div>
                </li>
              ))}
            </ul>
          </Card>
        ))
      )}
    </div>
  );
}

function Cases() {
  const { t, lang } = useI18n();
  const cases = useQuery<CaseRow[]>({ queryKey: ["pension-cases"], queryFn: () => api("/pension/cases") });
  if (cases.isLoading) return <Spinner />;
  if (!cases.data?.length)
    return (
      <Card>
        <Empty>{t("noData")}</Empty>
      </Card>
    );
  return (
    <Card>
      <ul className="divide-y divide-border">
        {cases.data.map((c) => (
          <li key={c.id}>
            <Link href={`/pension/case/?id=${c.id}`} className="flex items-center justify-between gap-3 px-5 py-3 text-sm hover:bg-surface-2">
              <span>
                <span className="font-medium">{(lang === "gu" ? c.employee_name_gu || c.employee_name_en : c.employee_name_en || c.employee_name_gu) ?? "—"}</span>
                <span className="ml-2 text-xs text-muted">{c.employee_code}</span>
              </span>
              <span className="flex items-center gap-2">
                <span className="tabular text-muted">{fmtDate(c.retirement_date)}</span>
                {!!c.errors && <Badge tone="danger">!</Badge>}
                {!!c.missing_documents && (
                  <Badge tone="warning">
                    {c.missing_documents} {t("missingDocs")}
                  </Badge>
                )}
                <Badge tone={c.status === "verified" ? "success" : "neutral"}>{c.status === "verified" ? t("verified") : t("draft")}</Badge>
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function Packs() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const router = useRouter();
  const { can } = useSession();
  const packs = useQuery<Omit<Pack, "definition">[]>({ queryKey: ["rule-packs"], queryFn: () => api("/pension/packs") });
  const imp = useMutation({
    mutationFn: () => api("/pension/packs/import-sample", { method: "POST" }),
    onSuccess: (p) => router.push(`/pension/pack/?id=${p.id}`),
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <div className="flex flex-col gap-4">
      {can("pension.rules.manage") && (
        <div>
          <Button variant="secondary" onClick={() => imp.mutate()} disabled={imp.isPending} data-testid="import-sample">
            <Upload size={16} /> {t("importSample")}
          </Button>
        </div>
      )}
      <Card>
        {!packs.data?.length ? (
          <Empty>{packs.isLoading ? <Spinner /> : t("noData")}</Empty>
        ) : (
          <ul className="divide-y divide-border">
            {packs.data.map((p) => (
              <li key={p.id}>
                <Link href={`/pension/pack/?id=${p.id}`} className="flex items-center justify-between gap-3 px-5 py-3 text-sm hover:bg-surface-2">
                  <span>
                    <span className="font-medium">{pick(p, "name", lang)}</span>
                    <span className="ml-2 text-xs text-muted">
                      <code>{p.key}</code> · {t("version")} {p.pack_version} · {p.scheme} · {fmtDate(p.effective_from)}
                      {p.effective_to ? ` – ${fmtDate(p.effective_to)}` : " →"}
                    </span>
                  </span>
                  <Badge tone={p.status === "approved" ? "success" : p.status === "draft" ? "warning" : "neutral"}>
                    {p.status === "approved" ? t("approved") : p.status === "draft" ? t("draft") : p.status}
                  </Badge>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}

export default function PensionPage() {
  const { t } = useI18n();
  const [tab, setTab] = useState<"calendar" | "cases" | "packs">("calendar");
  return (
    <>
      <PageHeader title={t("pension")} sub={t("previewNotice")} actions={<CalendarClock className="text-muted" />} />
      <Tabs
        value={tab}
        onChange={setTab}
        tabs={[
          { id: "calendar", label: t("retirementCalendar") },
          { id: "cases", label: t("pensionCases") },
          { id: "packs", label: t("rulePacks") },
        ]}
      />
      {tab === "calendar" && <Calendar />}
      {tab === "cases" && <Cases />}
      {tab === "packs" && <Packs />}
    </>
  );
}
