"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, ClipboardCopy, Download, Save, Undo2 } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, CardHeader, Empty, Field, Input, PageHeader, Select, Spinner } from "@/components/ui";
import { api, download } from "@/lib/api";
import { pick, useI18n } from "@/lib/i18n";
import { currentFy, money, monthName, type Projection, type Regime, type TaxDeduction, type TaxLine, type TaxPack } from "@/lib/salary";
import { useSession } from "@/lib/session";

type DeclForm = { regime: Regime; metro: boolean; rent_paid: string; other_income: string; investments: Record<string, string> };

function unionLines(a: TaxLine[], b: TaxLine[]): string[] {
  const keys = a.map((x) => x.key);
  b.forEach((x, i) => {
    if (keys.includes(x.key)) return;
    const prev = i ? b[i - 1].key : null;
    const at = prev && keys.includes(prev) ? keys.indexOf(prev) + 1 : keys.length;
    keys.splice(at, 0, x.key);
  });
  return keys;
}

function Declaration({ p, fy, employeeId }: { p: Projection; fy: number; employeeId: string }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const { can } = useSession();
  const pack = useQuery<TaxPack>({ queryKey: ["tax-pack", p.tax_pack.id], queryFn: () => api(`/salary/tax/packs/${p.tax_pack.id}`) });
  const deductions = ((pack.data?.definition?.deductions as TaxDeduction[] | undefined) ?? []).filter((d) => d.declared !== false);
  const d = p.declaration;
  const initial = (): DeclForm => ({
    regime: d?.regime ?? p.regime,
    metro: d?.metro ?? false,
    rent_paid: d?.rent_paid ?? "",
    other_income: d?.other_income ?? "",
    investments: { ...(d?.investments ?? {}) },
  });
  const [form, setForm] = useState<DeclForm>(initial);
  const [loadedFor, setLoadedFor] = useState<unknown>(d);
  if (d !== loadedFor) {
    setLoadedFor(d);
    setForm(initial());
  }
  const locked = d?.status === "verified";
  const editable = !locked && can("salary.write");
  const refresh = () => qc.invalidateQueries({ queryKey: ["tax-projection"] });
  const onErr = (e: unknown) => toast(errorText(e), "danger");
  const save = useMutation({
    mutationFn: () => {
      const body = {
        regime: form.regime,
        metro: form.metro,
        rent_paid: form.rent_paid || null,
        other_income: form.other_income || null,
        investments: Object.fromEntries(Object.entries(form.investments).filter(([, v]) => v !== "")),
      };
      return d
        ? api(`/salary/tax/declarations/${d.id}`, { method: "PATCH", body: { ...body, expected_version: d.version } })
        : api("/salary/tax/declarations", { method: "POST", body: { ...body, employee_id: employeeId, fy } });
    },
    onSuccess: () => (refresh(), toast(t("saved"))),
    onError: onErr,
  });
  const verify = useMutation({ mutationFn: () => api(`/salary/tax/declarations/${d?.id}/verify`, { method: "POST" }), onSuccess: refresh, onError: onErr });
  const reopen = useMutation({
    mutationFn: (reason: string) => api(`/salary/tax/declarations/${d?.id}/reopen`, { method: "POST", body: { reason } }),
    onSuccess: refresh,
    onError: onErr,
  });
  return (
    <Card>
      <CardHeader
        title={t("taxDeclaration")}
        actions={
          <>
            {d && <Badge tone={locked ? "success" : "warning"}>{locked ? t("verified") : t("draft")}</Badge>}
            {d && !locked && can("salary.check") && (
              <Button size="sm" variant="secondary" onClick={() => verify.mutate()}>
                <BadgeCheck size={14} /> {t("verify")}
              </Button>
            )}
            {locked && can("salary.check") && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  const r = prompt(t("reason"));
                  if (r && r.trim().length >= 5) reopen.mutate(r.trim());
                }}
              >
                <Undo2 size={14} /> {t("reopen")}
              </Button>
            )}
          </>
        }
      />
      <div className="grid gap-3 p-5 sm:grid-cols-2">
        <Field label={t("regime")}>
          <Select value={form.regime} disabled={!editable} onChange={(e) => setForm((f) => ({ ...f, regime: e.target.value as Regime }))} data-testid="decl-regime">
            <option value="new">{t("regimeNew")}</option>
            <option value="old">{t("regimeOld")}</option>
          </Select>
        </Field>
        <label className="flex items-center gap-2 self-end pb-2 text-sm">
          <input type="checkbox" checked={form.metro} disabled={!editable} onChange={(e) => setForm((f) => ({ ...f, metro: e.target.checked }))} /> {t("metroCity")}
        </label>
        <Field label={t("rentPaid")}>
          <Input inputMode="decimal" value={form.rent_paid} disabled={!editable} onChange={(e) => setForm((f) => ({ ...f, rent_paid: e.target.value }))} />
        </Field>
        <Field label={t("otherIncome")}>
          <Input inputMode="decimal" value={form.other_income} disabled={!editable} onChange={(e) => setForm((f) => ({ ...f, other_income: e.target.value }))} />
        </Field>
        {deductions.map((x) => (
          <Field key={x.key} label={`${x.section}${x.cap !== null && x.cap !== undefined ? ` (≤ ₹ ${money(String(x.cap))})` : ""}`}>
            <Input
              inputMode="decimal"
              title={pick(x, "label", lang)}
              value={form.investments[x.key] ?? ""}
              disabled={!editable}
              onChange={(e) => setForm((f) => ({ ...f, investments: { ...f.investments, [x.key]: e.target.value } }))}
            />
          </Field>
        ))}
        {editable && (
          <div className="sm:col-span-2">
            <Button onClick={() => save.mutate()} disabled={save.isPending} data-testid="save-declaration">
              <Save size={16} /> {t("save")}
            </Button>
          </div>
        )}
      </div>
    </Card>
  );
}

function CopyTds({ p }: { p: Projection }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const { can } = useSession();
  const [lineId, setLineId] = useState("");
  const [amount, setAmount] = useState("");
  const chosen = lineId || p.draft_lines[0]?.line_id || "";
  const value = amount || p.suggestion.monthly || "";
  const apply = useMutation({
    mutationFn: () => api("/salary/tax/apply-tds", { method: "POST", body: { line_id: chosen, fy: p.fy, amount: value, suggested: p.suggestion.monthly } }),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["tax-projection"] }), toast(t("saved"))),
    onError: (e) => toast(errorText(e), "danger"),
  });
  if (!can("salary.write")) return null;
  return (
    <Card>
      <CardHeader title={t("copyTdsToRun")} sub={t("copyTdsHint")} />
      <div className="p-5">
        {!p.draft_lines.length ? (
          <p className="text-sm text-muted">{t("noDraftBill")}</p>
        ) : (
          <div className="flex flex-wrap items-end gap-3">
            <Field label={t("month")}>
              <Select value={chosen} onChange={(e) => setLineId(e.target.value)}>
                {p.draft_lines.map((l) => (
                  <option key={l.line_id} value={l.line_id}>
                    {monthName(l.month, lang)} {l.year} (TDS {money(l.heads[p.tax_pack.tds_head] ?? "0")})
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="TDS (₹)">
              <Input inputMode="decimal" className="w-36" value={value} onChange={(e) => setAmount(e.target.value)} />
            </Field>
            <Button onClick={() => apply.mutate()} disabled={!chosen || value === "" || apply.isPending} data-testid="copy-tds">
              <ClipboardCopy size={16} /> {t("copyTdsToRun")}
            </Button>
          </div>
        )}
      </div>
    </Card>
  );
}

function TaxView() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const params = useSearchParams();
  const id = params.get("id") ?? "";
  const [fy, setFy] = useState(Number(params.get("fy")) || currentFy());
  const q = useQuery<Projection>({
    queryKey: ["tax-projection", id, fy],
    queryFn: () => api("/salary/tax/projection", { query: { employee_id: id, fy } }),
    enabled: !!id,
    retry: false,
  });
  const p = q.data;
  const fySelect = (
    <Select value={fy} onChange={(e) => setFy(Number(e.target.value))} aria-label={t("financialYear")} className="w-36">
      {Array.from({ length: 6 }, (_, i) => currentFy() + 1 - i).map((y) => (
        <option key={y} value={y}>
          {y}-{String(y + 1).slice(2)}
        </option>
      ))}
    </Select>
  );
  if (q.error)
    return (
      <>
        <PageHeader title={t("taxComputation")} actions={fySelect} />
        <Alert tone="warning">{errorText(q.error)}</Alert>
      </>
    );
  if (!p) return <Spinner />;
  const keys = unionLines(p.results.old.lines, p.results.new.lines);
  const by = { old: Object.fromEntries(p.results.old.lines.map((x) => [x.key, x])), new: Object.fromEntries(p.results.new.lines.map((x) => [x.key, x])) };
  const strong = new Set(["gross_salary", "income_from_salary", "gross_total_income", "total_income", "total_tax"]);
  return (
    <>
      <PageHeader
        title={`${t("taxComputation")} — ${pick(p.employee, "name", lang)}`}
        sub={[p.employee.employee_code, p.employee.designation, `${t("financialYear")} ${p.fy_label}`, `${pick(p.tax_pack, "name", lang)} v${p.tax_pack.version}`]
          .filter(Boolean)
          .join(" · ")}
        actions={
          <>
            {fySelect}
            <Button
              variant="secondary"
              onClick={() =>
                download(`/salary/tax/projection.xlsx?employee_id=${id}&fy=${fy}&lang=${lang}`, undefined, `tax-computation-${p.fy_label}.xlsx`).catch((e) =>
                  toast(errorText(e), "danger"),
                )
              }
            >
              <Download size={16} /> {t("exportExcel")}
            </Button>
          </>
        }
      />
      <div className="mb-4 flex flex-col gap-3">
        <Alert tone="warning">{lang === "gu" ? p.notice_gu : p.notice_en}</Alert>
        {p.tax_pack.status !== "approved" && <Alert tone="danger">{t("draftPackWarning")}</Alert>}
        {!!p.warnings.length && (
          <Alert>
            {p.warnings.map((w, i) => (
              <div key={i}>
                {w.code}
                {w.month ? ` (${w.month})` : ""}
                {w.keys ? `: ${w.keys.join(", ")}` : ""}
              </div>
            ))}
          </Alert>
        )}
      </div>
      <div className="mb-4 grid gap-3 sm:grid-cols-4">
        {[
          [`${t("annualTax")} (${p.regime === "old" ? t("regimeOld") : t("regimeNew")})`, money(p.annual_tax)],
          [t("tdsDeducted"), money(p.tds_deducted)],
          [t("monthsLeft"), String(p.suggestion.months_left)],
          [t("suggestedTds"), money(p.suggestion.monthly)],
        ].map(([k, v]) => (
          <Card key={k} className="p-4">
            <div className="text-xs text-muted">{k}</div>
            <div className="text-xl font-semibold tabular" data-testid={`tax-${k}`}>
              {v || "—"}
            </div>
          </Card>
        ))}
      </div>
      <div className="grid gap-4 xl:grid-cols-[1fr_420px]">
        <div className="flex flex-col gap-4">
          <Card className="overflow-auto">
            <CardHeader title={t("taxComputation")} sub={`${t("cheaperRegime")}: ${p.cheaper_regime === "old" ? t("regimeOld") : t("regimeNew")}`} />
            <table className="w-full text-sm">
              <thead className="text-xs text-muted">
                <tr>
                  <th className="px-5 py-2 text-left" />
                  <th className="px-2 text-left" />
                  {(["old", "new"] as const).map((r) => (
                    <th key={r} className={`px-5 text-right ${p.regime === r ? "text-primary" : ""}`}>
                      {r === "old" ? t("regimeOld") : t("regimeNew")}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {keys.map((k) => {
                  const meta = by.old[k] ?? by.new[k];
                  return (
                    <tr key={k} className={`border-t border-border ${strong.has(k) ? "font-semibold" : ""}`}>
                      <td className="px-5 py-1.5">{lang === "gu" ? meta.label_gu || meta.label_en : meta.label_en}</td>
                      <td className="px-2 text-xs text-muted">{meta.section}</td>
                      {(["old", "new"] as const).map((r) => (
                        <td key={r} className="px-5 text-right tabular" title={by[r][k]?.claimed ? `claimed ${by[r][k]?.claimed}` : undefined}>
                          {by[r][k] ? money(by[r][k].amount) || "0" : "—"}
                        </td>
                      ))}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </Card>
          <Card className="overflow-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-muted">
                <tr>
                  <th className="px-5 py-2 text-left">{t("month")}</th>
                  <th className="px-2 text-left" />
                  <th className="px-2 text-right">{t("gross")}</th>
                  <th className="px-5 text-right">TDS</th>
                </tr>
              </thead>
              <tbody>
                {p.months.map((m, i) => (
                  <tr key={i} className="border-t border-border">
                    <td className="px-5 py-1.5">
                      {monthName(m.month, lang)} {m.year}
                    </td>
                    <td className="px-2">
                      <Badge tone={m.source === "projected" ? "neutral" : m.source === "arrear" ? "info" : "success"}>
                        {m.source === "projected" ? t("projected") : m.source === "arrear" ? t("arrearRun") : t("drawn")}
                      </Badge>
                    </td>
                    <td className="px-2 text-right tabular">{money(m.gross)}</td>
                    <td className="px-5 text-right tabular">{money(m.tds)}</td>
                  </tr>
                ))}
                {!p.months.length && (
                  <tr>
                    <td colSpan={4}>
                      <Empty>{t("noData")}</Empty>
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </Card>
        </div>
        <div className="flex flex-col gap-4">
          <Declaration p={p} fy={fy} employeeId={id} />
          <CopyTds p={p} />
        </div>
      </div>
    </>
  );
}

export default function TaxPage() {
  return (
    <Suspense fallback={<Spinner />}>
      <TaxView />
    </Suspense>
  );
}
