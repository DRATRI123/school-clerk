"use client";

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CalendarClock, FileSpreadsheet, Users } from "lucide-react";
import Link from "next/link";

import { Badge, Card, CardHeader, Empty, PageHeader } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

function Stat({ icon: Icon, label, value, href }: { icon: any; label: string; value: React.ReactNode; href: string }) {
  return (
    <Link href={href}>
      <Card className="flex items-center gap-4 p-5 transition-colors hover:bg-surface-2">
        <div className="rounded-lg bg-accent p-2.5 text-primary">
          <Icon size={22} />
        </div>
        <div>
          <div className="text-2xl font-semibold tabular">{value}</div>
          <div className="text-sm text-muted">{label}</div>
        </div>
      </Card>
    </Link>
  );
}

export default function Dashboard() {
  const { t, lang } = useI18n();
  const { can, workspace } = useSession();
  const emps = useQuery({
    queryKey: ["employees", "all-for-dashboard"],
    queryFn: () => api("/data/employees", { query: { limit: 500 } }),
    enabled: can("employee.read"),
  });
  const forms = useQuery({
    queryKey: ["form-definitions"],
    queryFn: () => api("/data/form-definitions", { query: { limit: 200 } }),
    enabled: can("form.read"),
  });
  const sync = useQuery({ queryKey: ["sync-status"], queryFn: () => api("/sync/status"), enabled: can("sync.use") });

  const today = new Date();
  const inYear = new Date(today);
  inYear.setFullYear(today.getFullYear() + 1);
  const retiring = (emps.data?.items ?? [])
    .filter((e: any) => e.retirement_date && new Date(e.retirement_date) >= today && new Date(e.retirement_date) <= inYear)
    .sort((a: any, b: any) => a.retirement_date.localeCompare(b.retirement_date));

  return (
    <>
      <PageHeader title={t("dashboard")} sub={workspace?.workspace_name} />
      <div className="mb-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat icon={Users} label={t("activeEmployees")} value={emps.data?.total ?? "–"} href="/employees/" />
        <Stat icon={CalendarClock} label={t("retiringSoon")} value={emps.data ? retiring.length : "–"} href="/employees/" />
        <Stat icon={FileSpreadsheet} label={t("formsCount")} value={forms.data?.total ?? "–"} href="/forms/" />
        <Stat icon={AlertTriangle} label={t("openConflicts")} value={sync.data?.open_conflicts ?? "–"} href="/sync/" />
      </div>
      <Card>
        <CardHeader title={t("retiringSoon")} />
        {retiring.length === 0 ? (
          <Empty>{t("noData")}</Empty>
        ) : (
          <ul className="divide-y divide-border">
            {retiring.map((e: any) => (
              <li key={e.id} className="flex items-center justify-between px-5 py-3">
                <Link href={`/employees/view/?id=${e.id}`} className="font-medium hover:underline">
                  {(lang === "gu" ? e.name_gu : e.name_en) || e.name_en}
                  <span className="ml-2 text-sm font-normal text-muted">{e.designation}</span>
                </Link>
                <Badge tone="warning">{fmtDate(e.retirement_date)}</Badge>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}
