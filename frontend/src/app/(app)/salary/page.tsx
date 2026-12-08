"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Upload } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, CardHeader, Dialog, Empty, Field, Input, PageHeader, Select, Spinner, Tabs } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { pick, useI18n } from "@/lib/i18n";
import { currentFy, money, monthName, RUN_TONE, type Run, type SalaryPack, type TaxDeclaration, type TaxPack } from "@/lib/salary";
import { useSession } from "@/lib/session";

type School = { id: string; name_en: string; name_gu: string | null };
const thisYear = new Date().getFullYear();
const YEARS = Array.from({ length: 8 }, (_, i) => thisYear + 1 - i);

function usePacks() {
  return useQuery<SalaryPack[]>({ queryKey: ["salary-packs"], queryFn: () => api("/salary/packs") });
}

function useSchools() {
  return useQuery<{ items: School[] }>({ queryKey: ["schools-pick"], queryFn: () => api("/data/schools", { query: { limit: 200 } }) });
}

function NewRunDialog({ open, onClose, arrear }: { open: boolean; onClose: () => void; arrear: boolean }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const router = useRouter();
  const schools = useSchools();
  const packs = usePacks();
  const approved = packs.data?.filter((p) => p.status === "approved") ?? [];
  const now = new Date();
  const [f, setF] = useState({
    year: String(now.getFullYear()),
    month: String(now.getMonth() + 1),
    school_id: "",
    city_class: "",
    pack_id: "",
    base_pack_id: "",
    period_from: "",
    period_to: "",
    title: "",
  });
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF((x) => ({ ...x, [k]: e.target.value }));
  const create = useMutation<Run>({
    mutationFn: () =>
      api(arrear ? "/salary/arrears" : "/salary/runs", {
        method: "POST",
        body: {
          year: Number(f.year),
          month: Number(f.month),
          school_id: f.school_id || undefined,
          city_class: f.city_class || undefined,
          title: f.title || undefined,
          ...(arrear
            ? { pack_id: f.pack_id, base_pack_id: f.base_pack_id || undefined, period_from: f.period_from, period_to: f.period_to }
            : { pack_id: f.pack_id || undefined }),
        },
      }),
    onSuccess: (r) => router.push(`/salary/run/?id=${r.id}`),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const ready = arrear ? !!(f.pack_id && f.period_from && f.period_to) : true;
  return (
    <Dialog open={open} onClose={onClose} title={arrear ? t("newArrearRun") : t("newRun")}>
      <div className="flex flex-col gap-4">
        <div className="grid grid-cols-2 gap-3">
          <Field label={t("year")}>
            <Select value={f.year} onChange={set("year")}>
              {YEARS.map((y) => (
                <option key={y}>{y}</option>
              ))}
            </Select>
          </Field>
          <Field label={t("month")}>
            <Select value={f.month} onChange={set("month")}>
              {Array.from({ length: 12 }, (_, i) => (
                <option key={i} value={i + 1}>
                  {monthName(i + 1, lang)}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        <Field label={t("school")}>
          <Select value={f.school_id} onChange={set("school_id")}>
            <option value="">{t("allSchools")}</option>
            {schools.data?.items.map((s) => (
              <option key={s.id} value={s.id}>
                {pick(s, "name", lang)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("cityClass")}>
          <Select value={f.city_class} onChange={set("city_class")}>
            <option value="">—</option>
            {["X", "Y", "Z"].map((c) => (
              <option key={c}>{c}</option>
            ))}
          </Select>
        </Field>
        <Field label={arrear ? t("revisedPack") : t("payRules")}>
          <Select value={f.pack_id} onChange={set("pack_id")} data-testid="run-pack">
            <option value="">—</option>
            {approved.map((p) => (
              <option key={p.id} value={p.id}>
                {pick(p, "name", lang)} · v{p.pack_version}
              </option>
            ))}
          </Select>
        </Field>
        {arrear && (
          <>
            <Field label={t("basePack")}>
              <Select value={f.base_pack_id} onChange={set("base_pack_id")}>
                <option value="">—</option>
                {approved.map((p) => (
                  <option key={p.id} value={p.id}>
                    {pick(p, "name", lang)} · v{p.pack_version}
                  </option>
                ))}
              </Select>
            </Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label={t("periodFrom")}>
                <Input type="date" value={f.period_from} onChange={set("period_from")} />
              </Field>
              <Field label={t("periodTo")}>
                <Input type="date" value={f.period_to} onChange={set("period_to")} />
              </Field>
            </div>
            <Field label={t("remarks")}>
              <Input value={f.title} onChange={set("title")} />
            </Field>
          </>
        )}
        <Button onClick={() => create.mutate()} disabled={!ready || create.isPending} data-testid="create-run">
          {create.isPending ? <Spinner /> : <Plus size={16} />} {t("add")}
        </Button>
      </div>
    </Dialog>
  );
}

function Runs() {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const [year, setYear] = useState<string>("");
  const [dialog, setDialog] = useState<"" | "regular" | "arrear">("");
  const runs = useQuery<Run[]>({ queryKey: ["salary-runs", year], queryFn: () => api("/salary/runs", { query: { year: year || undefined } }) });
  const packs = usePacks();
  const noPack = packs.data && !packs.data.some((p) => p.status === "approved");
  return (
    <div className="flex flex-col gap-4">
      {noPack && <Alert tone="warning">{t("noSalaryPack")}</Alert>}
      <div className="flex flex-wrap items-center gap-3">
        <Select value={year} onChange={(e) => setYear(e.target.value)} className="w-32" aria-label={t("year")}>
          <option value="">—</option>
          {YEARS.map((y) => (
            <option key={y}>{y}</option>
          ))}
        </Select>
        {can("salary.write") && (
          <>
            <Button onClick={() => setDialog("regular")} disabled={!!noPack} data-testid="new-run">
              <Plus size={16} /> {t("newRun")}
            </Button>
            <Button variant="secondary" onClick={() => setDialog("arrear")} disabled={!!noPack}>
              <Plus size={16} /> {t("newArrearRun")}
            </Button>
          </>
        )}
      </div>
      <Card className="overflow-auto">
        {runs.isLoading ? (
          <Empty>
            <Spinner />
          </Empty>
        ) : !runs.data?.length ? (
          <Empty>{t("noData")}</Empty>
        ) : (
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-muted">
              <tr>
                <th className="px-5 py-2">{t("month")}</th>
                <th className="px-2">{t("runKind")}</th>
                <th className="px-2">{t("school")}</th>
                <th className="px-2 text-right">{t("employeesCount")}</th>
                <th className="px-2 text-right">{t("gross")}</th>
                <th className="px-2 text-right">{t("netPay")}</th>
                <th className="px-5" />
              </tr>
            </thead>
            <tbody>
              {runs.data.map((r) => (
                <tr key={r.id} className="border-t border-border" data-testid="salary-run">
                  <td className="px-5 py-2">
                    <Link href={`/salary/run/?id=${r.id}`} className="font-medium hover:underline">
                      {monthName(r.month, lang)} {r.year}
                    </Link>
                    {r.title && <div className="text-xs text-muted">{r.title}</div>}
                  </td>
                  <td className="px-2">
                    {r.kind === "arrear" ? t("arrearRun") : t("regularRun")}
                    {r.kind === "arrear" && r.period_from && (
                      <div className="text-xs text-muted">
                        {fmtDate(r.period_from)} – {fmtDate(r.period_to)}
                      </div>
                    )}
                  </td>
                  <td className="px-2">{(lang === "gu" ? r.school_name_gu || r.school_name_en : r.school_name_en) || t("allSchools")}</td>
                  <td className="px-2 text-right tabular">{r.totals?.employees ?? ""}</td>
                  <td className="px-2 text-right tabular">{money(r.totals?.gross)}</td>
                  <td className="px-2 text-right tabular font-medium">{money(r.totals?.net)}</td>
                  <td className="px-5 text-right">
                    <Badge tone={RUN_TONE[r.status]}>{t(r.status)}</Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      {dialog && <NewRunDialog open onClose={() => setDialog("")} arrear={dialog === "arrear"} />}
    </div>
  );
}

function Packs() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const router = useRouter();
  const { can } = useSession();
  const packs = usePacks();
  const imp = useMutation<SalaryPack>({
    mutationFn: () => api("/salary/packs/import-sample", { method: "POST" }),
    onSuccess: (p) => router.push(`/salary/pack/?id=${p.id}`),
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <div className="flex flex-col gap-4">
      {can("salary.rules.manage") && (
        <div>
          <Button variant="secondary" onClick={() => imp.mutate()} disabled={imp.isPending} data-testid="import-salary-sample">
            <Upload size={16} /> {t("importSalarySample")}
          </Button>
        </div>
      )}
      <Card>
        {!packs.data?.length ? (
          <Empty>{packs.isLoading ? <Spinner /> : t("noData")}</Empty>
        ) : (
          <table className="w-full text-sm">
            <tbody>
              {packs.data.map((p) => (
                <tr key={p.id} className="border-t border-border first:border-0">
                  <td className="px-5 py-2">
                    <Link href={`/salary/pack/?id=${p.id}`} className="font-medium hover:underline">
                      {pick(p, "name", lang)}
                    </Link>
                    <div className="text-xs text-muted">
                      {p.key} · {t("version")} {p.pack_version} · {fmtDate(p.effective_from)}
                    </div>
                  </td>
                  <td className="px-2 text-right tabular">{p.heads}</td>
                  <td className="px-5 text-right">
                    <Badge tone={p.status === "approved" ? "success" : p.status === "draft" ? "warning" : "neutral"}>
                      {p.status === "approved" ? t("approved") : p.status === "draft" ? t("draft") : p.status}
                    </Badge>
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

type IncRow = {
  employee_id: string;
  employee_code: string | null;
  name_gu: string | null;
  name_en: string | null;
  eligible: boolean;
  reason: string | null;
  pay_level: string | null;
  pay_before: string | null;
  pay_after: string | null;
  service_event_id: string | null;
};

function Increments() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const { can } = useSession();
  const [year, setYear] = useState(String(thisYear));
  const [sel, setSel] = useState<Record<string, boolean>>({});
  const q = useQuery<{ date: string; rows: IncRow[]; notice_en: string; notice_gu: string }>({
    queryKey: ["salary-increments", year],
    queryFn: () => api("/salary/increments", { query: { year } }),
  });
  const create = useMutation<{ created: unknown[]; skipped: unknown[] }>({
    mutationFn: () =>
      api("/salary/increments", { method: "POST", body: { year: Number(year), employee_ids: Object.keys(sel).filter((k) => sel[k]) } }),
    onSuccess: (r) => {
      toast(`${t("saved")}: ${r.created.length}`);
      setSel({});
      qc.invalidateQueries({ queryKey: ["salary-increments"] });
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  if (q.error) return <Alert tone="warning">{errorText(q.error)}</Alert>;
  const chosen = Object.values(sel).filter(Boolean).length;
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <Select value={year} onChange={(e) => setYear(e.target.value)} className="w-32" aria-label={t("year")}>
          {YEARS.map((y) => (
            <option key={y}>{y}</option>
          ))}
        </Select>
        {q.data && (
          <span className="text-sm text-muted">
            {t("incrementDate")}: {fmtDate(q.data.date)}
          </span>
        )}
        {can("salary.write") && (
          <Button onClick={() => create.mutate()} disabled={!chosen || create.isPending}>
            {t("enterIncrements")} ({chosen})
          </Button>
        )}
      </div>
      {q.data && <Alert>{lang === "gu" ? q.data.notice_gu : q.data.notice_en}</Alert>}
      <Card className="overflow-auto">
        {!q.data ? (
          <Empty>
            <Spinner />
          </Empty>
        ) : !q.data.rows.length ? (
          <Empty>{t("noData")}</Empty>
        ) : (
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-muted">
              <tr>
                <th className="px-5 py-2" />
                <th className="px-2">{t("employee")}</th>
                <th className="px-2">Level</th>
                <th className="px-2 text-right">{t("payBefore")}</th>
                <th className="px-2 text-right">{t("payAfter")}</th>
                <th className="px-5" />
              </tr>
            </thead>
            <tbody>
              {q.data.rows.map((r) => (
                <tr key={r.employee_id} className="border-t border-border">
                  <td className="px-5 py-2">
                    <input
                      type="checkbox"
                      disabled={!r.eligible}
                      checked={!!sel[r.employee_id]}
                      onChange={(e) => setSel((s) => ({ ...s, [r.employee_id]: e.target.checked }))}
                      aria-label={pick(r, "name", lang)}
                    />
                  </td>
                  <td className="px-2">
                    {pick(r, "name", lang)} <span className="text-xs text-muted">{r.employee_code}</span>
                  </td>
                  <td className="px-2">{r.pay_level}</td>
                  <td className="px-2 text-right tabular">{money(r.pay_before)}</td>
                  <td className="px-2 text-right tabular font-medium">{money(r.pay_after)}</td>
                  <td className="px-5 text-right">
                    {r.eligible ? <Badge tone="success">{t("eligible")}</Badge> : <Badge tone="neutral">{r.reason}</Badge>}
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

function TaxTab() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const router = useRouter();
  const { can } = useSession();
  const [fy, setFy] = useState(currentFy());
  const [emp, setEmp] = useState("");
  const packs = useQuery<TaxPack[]>({ queryKey: ["tax-packs"], queryFn: () => api("/salary/tax/packs") });
  const decls = useQuery<TaxDeclaration[]>({ queryKey: ["tax-declarations", fy], queryFn: () => api("/salary/tax/declarations", { query: { fy } }) });
  const employees = useQuery<{ items: { id: string; name_en: string; name_gu: string | null; employee_code: string | null }[] }>({
    queryKey: ["employees-pick-200"],
    queryFn: () => api("/data/employees", { query: { limit: 200 } }),
  });
  const imp = useMutation<TaxPack>({
    mutationFn: () => api("/salary/tax/packs/import-sample", { method: "POST" }),
    onSuccess: (p) => router.push(`/salary/tax-pack/?id=${p.id}`),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const noPack = packs.data && !packs.data.some((p) => p.status === "approved" && p.fy === fy);
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <Select value={fy} onChange={(e) => setFy(Number(e.target.value))} className="w-36" aria-label={t("financialYear")}>
          {Array.from({ length: 6 }, (_, i) => currentFy() + 1 - i).map((y) => (
            <option key={y} value={y}>
              {y}-{String(y + 1).slice(2)}
            </option>
          ))}
        </Select>
        <Select value={emp} onChange={(e) => setEmp(e.target.value)} className="w-72" aria-label={t("employee")} data-testid="tax-employee">
          <option value="">{t("employee")}…</option>
          {employees.data?.items.map((e) => (
            <option key={e.id} value={e.id}>
              {pick(e, "name", lang)} {e.employee_code ? `(${e.employee_code})` : ""}
            </option>
          ))}
        </Select>
        <Button onClick={() => router.push(`/salary/tax/?id=${emp}&fy=${fy}`)} disabled={!emp} data-testid="open-tax">
          {t("openProjection")}
        </Button>
      </div>
      {noPack && <Alert tone="warning">{t("noTaxPack")}</Alert>}
      <Card>
        <CardHeader
          title={t("taxPacks")}
          actions={
            can("salary.tax.manage") && (
              <Button size="sm" variant="secondary" onClick={() => imp.mutate()} disabled={imp.isPending} data-testid="import-tax-sample">
                <Upload size={14} /> {t("importTaxSample")}
              </Button>
            )
          }
        />
        {!packs.data?.length ? (
          <Empty>{packs.isLoading ? <Spinner /> : t("noData")}</Empty>
        ) : (
          <table className="w-full text-sm">
            <tbody>
              {packs.data.map((p) => (
                <tr key={p.id} className="border-t border-border">
                  <td className="px-5 py-2">
                    <Link href={`/salary/tax-pack/?id=${p.id}`} className="font-medium hover:underline">
                      {pick(p, "name", lang)}
                    </Link>
                    <div className="text-xs text-muted">
                      {t("financialYearShort")} {p.fy_label} · {t("version")} {p.pack_version}
                    </div>
                  </td>
                  <td className="px-5 text-right">
                    <Badge tone={p.status === "approved" ? "success" : p.status === "draft" ? "warning" : "neutral"}>
                      {p.status === "approved" ? t("approved") : p.status === "draft" ? t("draft") : p.status}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <Card>
        <CardHeader title={t("taxDeclarations")} />
        {!decls.data?.length ? (
          <Empty>{decls.isLoading ? <Spinner /> : t("noData")}</Empty>
        ) : (
          <table className="w-full text-sm">
            <tbody>
              {decls.data.map((d) => (
                <tr key={d.id} className="border-t border-border">
                  <td className="px-5 py-2">
                    <Link href={`/salary/tax/?id=${d.employee_id}&fy=${d.fy}`} className="font-medium hover:underline">
                      {pick(d, "name", lang)}
                    </Link>{" "}
                    <span className="text-xs text-muted">{d.employee_code}</span>
                  </td>
                  <td className="px-2">{d.regime === "old" ? t("regimeOld") : t("regimeNew")}</td>
                  <td className="px-5 text-right">
                    <Badge tone={d.status === "verified" ? "success" : "warning"}>{d.status === "verified" ? t("verified") : t("draft")}</Badge>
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

export default function SalaryPage() {
  const { t } = useI18n();
  const [tab, setTab] = useState<"runs" | "packs" | "increments" | "tax">("runs");
  return (
    <>
      <PageHeader title={t("salary")} />
      <Tabs
        value={tab}
        onChange={setTab}
        tabs={[
          { id: "runs", label: t("salaryRuns") },
          { id: "packs", label: t("payRules") },
          { id: "increments", label: t("increments") },
          { id: "tax", label: t("incomeTax") },
        ]}
      />
      {tab === "tax" && <TaxTab />}
      {tab === "runs" && <Runs />}
      {tab === "packs" && <Packs />}
      {tab === "increments" && <Increments />}
    </>
  );
}
