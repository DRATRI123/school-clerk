"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, FileDown, FileSpreadsheet, Play, Plus, Save, X } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Button, Card, CardHeader, Dialog, Empty, Field, Input, PageHeader, Select, Spinner } from "@/components/ui";
import { api, download } from "@/lib/api";
import { pick, useI18n } from "@/lib/i18n";
import {
  AGG_LABELS,
  type AggFn,
  aggKey,
  emptyQuery,
  fmtCell,
  type MetaField,
  NUMERIC_TYPES,
  OP_LABELS,
  OPS_WITHOUT_VALUE,
  PERIOD_LABELS,
  type ReportFilter,
  type ReportMeta,
  type ReportQuery,
  type ReportResult,
  type ResultColumn,
  type SavedReport,
} from "@/lib/reports";
import { useSession } from "@/lib/session";

import { ReportChart } from "../chart";

const lbl = (pair: [string, string] | undefined, lang: string, fallback: string) => (pair ? pair[lang === "en" ? 0 : 1] : fallback);

function inputType(f?: MetaField) {
  if (!f) return "text";
  if (f.kind === "date" || f.kind === "datetime") return "date";
  if (f.kind === "decimal" || f.kind === "number") return "number";
  return "text";
}

function opsFor(f: MetaField | undefined, all: string[]) {
  if (!f) return all;
  return all.filter((op) => {
    if (op === "relative") return f.kind === "date" || f.kind === "datetime";
    if (op === "contains" || op === "starts_with") return f.kind === "text";
    return true;
  });
}

function filterValue(op: string, raw: string): unknown {
  if (op === "in" || op === "not_in") return raw.split(",").map((s) => s.trim()).filter(Boolean);
  return raw;
}

// ------------------------------------------------------------------ results
function ResultsTable({ result }: { result: ReportResult }) {
  const { t, lang } = useI18n();
  const cols: ResultColumn[] = [...result.group_columns, ...result.columns, ...result.aggregate_columns];
  const label = (c: ResultColumn) => pick(c, "label", lang) || c.key;
  const cell = (c: ResultColumn, v: unknown) => (
    <td key={c.key} className={`px-3 py-1.5 ${NUMERIC_TYPES.has(c.type) ? "text-right tabular" : ""}`}>
      {fmtCell(v, c.type)}
    </td>
  );
  const body: React.ReactNode[] = [];
  if (result.group_columns.length) {
    result.groups.forEach((g, gi) => {
      g.rows.forEach((r, ri) =>
        body.push(
          <tr key={`d${gi}-${ri}`} className="border-t border-border">
            {cols.map((c) => cell(c, c.key in g.key ? g.key[c.key] : r[c.key]))}
          </tr>,
        ),
      );
      body.push(
        <tr key={`s${gi}`} className="border-t border-border bg-surface-2 font-semibold" data-testid="subtotal-row">
          {cols.map((c, i) =>
            c.key in g.key
              ? cell(c, g.key[c.key] ?? "—")
              : c.key in g.aggregates
                ? cell(c, g.aggregates[c.key])
                : i === result.group_columns.length && result.columns.length ? (
                    <td key={c.key} className="px-3 py-1.5">
                      {t("subtotal")} ({g.count})
                    </td>
                  ) : (
                    <td key={c.key} />
                  ),
          )}
        </tr>,
      );
    });
  } else {
    result.rows.forEach((r, i) =>
      body.push(
        <tr key={i} className="border-t border-border">
          {cols.map((c) => cell(c, r[c.key]))}
        </tr>,
      ),
    );
  }
  const total = result.grand_total;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm" data-testid="report-table">
        <thead>
          <tr className="bg-surface-2 text-left">
            {cols.map((c) => (
              <th key={c.key} className={`px-3 py-2 font-medium ${NUMERIC_TYPES.has(c.type) ? "text-right" : ""}`}>
                {label(c)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{body}</tbody>
        {total && (
          <tfoot>
            <tr className="border-t-2 border-border font-bold" data-testid="grand-total">
              {cols.map((c, i) =>
                c.key in total ? (
                  cell(c, total[c.key])
                ) : i === 0 ? (
                  <td key={c.key} className="px-3 py-2">
                    {t("grandTotal")} ({result.total_rows})
                  </td>
                ) : (
                  <td key={c.key} />
                ),
              )}
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}

// ------------------------------------------------------------------ builder
function Section({ title, children, action }: { title: string; children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <div className="border-t border-border px-5 py-4 first:border-0">
      <div className="mb-2 flex items-center justify-between">
        <h3 className="text-sm font-semibold">{title}</h3>
        {action}
      </div>
      {children}
    </div>
  );
}

function Builder({ meta, saved }: { meta: ReportMeta; saved: SavedReport | null }) {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const qc = useQueryClient();
  const router = useRouter();
  const [q, setQ] = useState<ReportQuery>(() => saved?.definition ?? emptyQuery(meta.entities[0]?.entity ?? "employee"));
  const [params, setParams] = useState<Record<string, string | string[]>>({});
  const [result, setResult] = useState<ReportResult | null>(null);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState({ en: saved?.name_en ?? "", gu: saved?.name_gu ?? "", shared: saved?.shared ?? false });

  const entity = meta.entities.find((e) => e.entity === q.entity);
  const fields = useMemo(() => entity?.fields ?? [], [entity]);
  const byPath = useMemo(() => new Map(fields.map((f) => [f.path, f])), [fields]);
  const filterable = fields.filter((f) => f.filterable);
  const fLabel = (path: string) => {
    const f = byPath.get(path);
    return f ? pick(f, "label", lang) : path;
  };
  const set = (patch: Partial<ReportQuery>) => {
    setQ((old) => ({ ...old, ...patch }));
  };
  const paramFilters = q.filters.filter((f) => f.param);
  const body = () => ({
    query: q,
    params: Object.fromEntries(Object.entries(params).filter(([, v]) => (Array.isArray(v) ? v.every(Boolean) : v !== ""))),
  });

  const run = useMutation({
    mutationFn: () => api<ReportResult>("/reports/run", { method: "POST", body: body() }),
    onSuccess: (r) => setResult(r),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const save = useMutation({
    mutationFn: () => {
      const payload = { name_en: name.en, name_gu: name.gu || null, shared: name.shared, definition: q };
      return saved?.is_mine
        ? api<SavedReport>(`/reports/saved/${saved.id}`, { method: "PATCH", body: payload })
        : api<SavedReport>("/reports/saved", { method: "POST", body: payload });
    },
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["reports-saved"] });
      qc.invalidateQueries({ queryKey: ["report", r.id] });
      setSaving(false);
      toast(t("saved"));
      if (!saved || saved.id !== r.id) router.replace(`/reports/builder/?id=${r.id}`);
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  const exportAs = async (format: "xlsx" | "pdf") => {
    try {
      const fname = (saved?.name_en || q.entity).replace(/[^A-Za-z0-9_-]+/g, "-");
      await download("/reports/export", { ...body(), format, lang, title: saved ? pick(saved, "name", lang) : undefined }, `${fname}.${format}`);
    } catch (e) {
      toast(errorText(e), "danger");
    }
  };

  const toggleColumn = (path: string) =>
    set({ columns: q.columns.some((c) => c.field === path) ? q.columns.filter((c) => c.field !== path) : [...q.columns, { field: path }] });
  const setFilter = (i: number, patch: Partial<ReportFilter>) => set({ filters: q.filters.map((f, j) => (j === i ? { ...f, ...patch } : f)) });
  const aggOptions = (fn: AggFn) => (fn === "count" ? [] : fn === "sum" || fn === "avg" ? fields.filter((f) => f.aggregatable) : filterable);
  const sortOptions = [
    ...filterable.map((f) => ({ value: f.path, label: pick(f, "label", lang) })),
    ...q.aggregates.map((a) => ({ value: aggKey(a), label: `${lbl(AGG_LABELS[a.fn], lang, a.fn)} ${a.field ? fLabel(a.field) : ""}` })),
  ];
  // group columns by relation prefix for the checklist
  const sections = useMemo(() => {
    const m = new Map<string, MetaField[]>();
    for (const f of fields) {
      const prefix = f.path.split(".").slice(0, -1).join(".");
      m.set(prefix, [...(m.get(prefix) ?? []), f]);
    }
    return [...m.entries()];
  }, [fields]);

  return (
    <div>
      <PageHeader
        title={saved ? pick(saved, "name", lang) : t("reportBuilder")}
        actions={
          <>
            <Link href="/reports/">
              <Button variant="ghost">
                <ArrowLeft size={16} /> {t("reports")}
              </Button>
            </Link>
            {can("report.design") && (!saved || saved.is_mine) && (
              <Button variant="secondary" onClick={() => setSaving(true)}>
                <Save size={16} /> {t("save")}
              </Button>
            )}
          </>
        }
      />
      <div className="grid gap-6 xl:grid-cols-[380px_1fr]">
        <Card className="self-start">
          <Section title={t("reportSource")}>
            <Select
              value={q.entity}
              aria-label={t("reportSource")}
              onChange={(e) => {
                setQ(emptyQuery(e.target.value));
                setResult(null);
              }}
            >
              {meta.entities.map((e) => (
                <option key={e.entity} value={e.entity}>
                  {pick(e, "label", lang)}
                </option>
              ))}
            </Select>
          </Section>

          <Section title={t("reportColumns")}>
            <div className="max-h-64 overflow-auto pr-1 text-sm">
              {sections.map(([prefix, list]) => (
                <div key={prefix || "root"} className="mb-2">
                  {prefix && <div className="mb-1 text-xs font-semibold uppercase text-muted">{prefix}</div>}
                  {list.map((f) => (
                    <label key={f.path} className="flex items-center gap-2 py-0.5">
                      <input type="checkbox" checked={q.columns.some((c) => c.field === f.path)} onChange={() => toggleColumn(f.path)} />
                      <span>{pick(f, "label", lang)}</span>
                      {f.sensitive && !meta.can_see_sensitive && <span className="text-xs text-muted">••••</span>}
                    </label>
                  ))}
                </div>
              ))}
            </div>
          </Section>

          <Section
            title={t("reportFilters")}
            action={
              <Button size="sm" variant="ghost" onClick={() => set({ filters: [...q.filters, { field: filterable[0]?.path ?? "", op: "eq", value: "" }] })}>
                <Plus size={14} /> {t("addFilter")}
              </Button>
            }
          >
            {q.filters.length > 1 && (
              <Select className="mb-2" value={q.match} onChange={(e) => set({ match: e.target.value as "all" | "any" })} aria-label={t("matchAll")}>
                <option value="all">{t("matchAll")}</option>
                <option value="any">{t("matchAny")}</option>
              </Select>
            )}
            <div className="flex flex-col gap-3">
              {q.filters.map((f, i) => {
                const mf = byPath.get(f.field);
                return (
                  <div key={i} className="rounded-lg border border-border p-2" data-testid="filter-row">
                    <div className="flex gap-1">
                      <Select value={f.field} onChange={(e) => setFilter(i, { field: e.target.value, value: "", value2: undefined })} aria-label={t("reportFilters")}>
                        {filterable.map((x) => (
                          <option key={x.path} value={x.path}>
                            {pick(x, "label", lang)}
                          </option>
                        ))}
                      </Select>
                      <Button size="sm" variant="ghost" aria-label={t("delete")} onClick={() => set({ filters: q.filters.filter((_, j) => j !== i) })}>
                        <X size={14} />
                      </Button>
                    </div>
                    <Select
                      className="mt-1"
                      value={f.op}
                      onChange={(e) => setFilter(i, { op: e.target.value, value: e.target.value === "relative" ? "this_year" : "" })}
                      aria-label="operator"
                    >
                      {opsFor(mf, meta.operators).map((op) => (
                        <option key={op} value={op}>
                          {lbl(OP_LABELS[op], lang, op)}
                        </option>
                      ))}
                    </Select>
                    {f.op === "relative" ? (
                      <Select className="mt-1" value={String(f.value ?? "")} onChange={(e) => setFilter(i, { value: e.target.value })} aria-label="period">
                        {meta.relative_periods.map((p) => (
                          <option key={p} value={p}>
                            {lbl(PERIOD_LABELS[p], lang, p)}
                          </option>
                        ))}
                      </Select>
                    ) : (
                      !OPS_WITHOUT_VALUE.has(f.op) && (
                        <div className="mt-1 flex gap-1">
                          <Input
                            type={f.op === "in" || f.op === "not_in" ? "text" : inputType(mf)}
                            value={Array.isArray(f.value) ? f.value.join(", ") : String(f.value ?? "")}
                            onChange={(e) => setFilter(i, { value: filterValue(f.op, e.target.value) })}
                            aria-label="value"
                          />
                          {f.op === "between" && (
                            <Input type={inputType(mf)} value={String(f.value2 ?? "")} onChange={(e) => setFilter(i, { value2: e.target.value })} aria-label="value 2" />
                          )}
                        </div>
                      )
                    )}
                    {!OPS_WITHOUT_VALUE.has(f.op) && f.op !== "relative" && (
                      <Input
                        className="mt-1 h-8 text-xs"
                        placeholder={t("runParameter")}
                        value={f.param ?? ""}
                        onChange={(e) => setFilter(i, { param: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_") || undefined })}
                      />
                    )}
                  </div>
                );
              })}
            </div>
          </Section>

          <Section title={t("reportGroupBy")}>
            <div className="flex flex-col gap-1">
              {[0, 1, 2].slice(0, Math.min(3, q.group_by.length + 1)).map((i) => (
                <Select
                  key={i}
                  value={q.group_by[i] ?? ""}
                  aria-label={t("reportGroupBy")}
                  onChange={(e) => {
                    const g = [...q.group_by];
                    if (e.target.value) g[i] = e.target.value;
                    else g.splice(i, 1);
                    set({ group_by: g, sort: q.sort.filter((s) => !q.group_by.includes(s.field) || g.includes(s.field)) });
                  }}
                >
                  <option value="">—</option>
                  {filterable.map((f) => (
                    <option key={f.path} value={f.path}>
                      {pick(f, "label", lang)}
                    </option>
                  ))}
                </Select>
              ))}
            </div>
          </Section>

          <Section
            title={t("reportTotals")}
            action={
              <Button size="sm" variant="ghost" onClick={() => !q.aggregates.some((a) => a.fn === "count") && set({ aggregates: [...q.aggregates, { fn: "count" }] })}>
                <Plus size={14} /> {t("addTotal")}
              </Button>
            }
          >
            <div className="flex flex-col gap-1">
              {q.aggregates.map((a, i) => (
                <div key={i} className="flex gap-1">
                  <Select
                    value={a.fn}
                    aria-label={t("reportTotals")}
                    onChange={(e) => {
                      const fn = e.target.value as AggFn;
                      const opts = aggOptions(fn);
                      set({ aggregates: q.aggregates.map((x, j) => (j === i ? { fn, field: fn === "count" ? null : (opts.find((o) => o.path === a.field)?.path ?? opts[0]?.path) } : x)) });
                    }}
                  >
                    {meta.aggregates.map((fn) => (
                      <option key={fn} value={fn}>
                        {lbl(AGG_LABELS[fn], lang, fn)}
                      </option>
                    ))}
                  </Select>
                  {a.fn !== "count" && (
                    <Select
                      value={a.field ?? ""}
                      aria-label="field"
                      onChange={(e) => set({ aggregates: q.aggregates.map((x, j) => (j === i ? { ...x, field: e.target.value } : x)) })}
                    >
                      {aggOptions(a.fn).map((f) => (
                        <option key={f.path} value={f.path}>
                          {pick(f, "label", lang)}
                        </option>
                      ))}
                    </Select>
                  )}
                  <Button size="sm" variant="ghost" aria-label={t("delete")} onClick={() => set({ aggregates: q.aggregates.filter((_, j) => j !== i), sort: q.sort.filter((s) => s.field !== aggKey(a)) })}>
                    <X size={14} />
                  </Button>
                </div>
              ))}
            </div>
          </Section>

          <Section
            title={t("reportSort")}
            action={
              <Button size="sm" variant="ghost" onClick={() => sortOptions[0] && set({ sort: [...q.sort, { field: sortOptions[0].value, direction: "asc" }] })}>
                <Plus size={14} /> {t("addSort")}
              </Button>
            }
          >
            <div className="flex flex-col gap-1">
              {q.sort.map((s, i) => (
                <div key={i} className="flex gap-1">
                  <Select value={s.field} aria-label={t("reportSort")} onChange={(e) => set({ sort: q.sort.map((x, j) => (j === i ? { ...x, field: e.target.value } : x)) })}>
                    {sortOptions.map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </Select>
                  <Select
                    className="w-32"
                    value={s.direction}
                    aria-label="direction"
                    onChange={(e) => set({ sort: q.sort.map((x, j) => (j === i ? { ...x, direction: e.target.value as "asc" | "desc" } : x)) })}
                  >
                    <option value="asc">{t("ascending")}</option>
                    <option value="desc">{t("descending")}</option>
                  </Select>
                  <Button size="sm" variant="ghost" aria-label={t("delete")} onClick={() => set({ sort: q.sort.filter((_, j) => j !== i) })}>
                    <X size={14} />
                  </Button>
                </div>
              ))}
            </div>
          </Section>

          <Section title={t("chartType")}>
            <div className="flex gap-2">
              <Select
                value={q.chart?.type ?? ""}
                aria-label={t("chartType")}
                onChange={(e) => set({ chart: e.target.value ? { type: e.target.value as "bar" | "line" | "pie" } : null })}
              >
                <option value="">{t("noChart")}</option>
                <option value="bar">{t("barChart")}</option>
                <option value="line">{t("lineChart")}</option>
                <option value="pie">{t("pieChart")}</option>
              </Select>
              <Input
                type="number"
                min={1}
                max={5000}
                className="w-28"
                aria-label={t("rowLimit")}
                title={t("rowLimit")}
                value={q.limit}
                onChange={(e) => set({ limit: Math.max(1, Math.min(5000, Number(e.target.value) || 1)) })}
              />
            </div>
          </Section>
        </Card>

        <div className="flex min-w-0 flex-col gap-4">
          <Card>
            <div className="flex flex-wrap items-end gap-2 px-5 py-4">
              {paramFilters.map((f) => (
                <Field key={f.param} label={`${f.param} (${fLabel(f.field)})`}>
                  <div className="flex gap-1">
                    {(f.op === "between" ? [0, 1] : [0]).map((k) => (
                      <Input
                        key={k}
                        type={inputType(byPath.get(f.field))}
                        value={String((f.op === "between" ? (params[f.param!] as string[] | undefined)?.[k] : (params[f.param!] as string | undefined)) ?? "")}
                        onChange={(e) =>
                          setParams((p) => {
                            if (f.op !== "between") return { ...p, [f.param!]: e.target.value };
                            const cur = [...((p[f.param!] as string[] | undefined) ?? ["", ""])];
                            cur[k] = e.target.value;
                            return { ...p, [f.param!]: cur };
                          })
                        }
                      />
                    ))}
                  </div>
                </Field>
              ))}
              <Button onClick={() => run.mutate()} disabled={run.isPending || !(q.columns.length || q.group_by.length || q.aggregates.length)}>
                {run.isPending ? <Spinner /> : <Play size={16} />} {t("runReport")}
              </Button>
              <Button variant="secondary" onClick={() => exportAs("xlsx")} disabled={!result}>
                <FileSpreadsheet size={16} /> {t("exportXlsx")}
              </Button>
              <Button variant="secondary" onClick={() => exportAs("pdf")} disabled={!result}>
                <FileDown size={16} /> {t("exportPdf")}
              </Button>
            </div>
          </Card>
          {result && (
            <>
              {result.chart && q.chart && (
                <Card className="p-5">
                  <ReportChart chart={{ ...result.chart, type: q.chart.type }} />
                </Card>
              )}
              <Card>
                <CardHeader
                  title={`${pick(result, "entity_label", lang)} · ${t("records")}: ${result.total_rows}`}
                  sub={lang === "gu" ? result.notice_gu : result.notice_en}
                />
                {result.truncated && (
                  <div className="px-5 pt-3">
                    <Alert tone="warning">{t("truncatedNote")}</Alert>
                  </div>
                )}
                {result.columns.some((c) => c.masked) && (
                  <div className="px-5 pt-3">
                    <Alert>{t("maskedNote")}</Alert>
                  </div>
                )}
                {result.total_rows === 0 ? <Empty>{t("noData")}</Empty> : <ResultsTable result={result} />}
              </Card>
            </>
          )}
        </div>
      </div>

      <Dialog open={saving} onClose={() => setSaving(false)} title={t("save")}>
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <Field label={`${t("reportName")} (English)`}>
            <Input required value={name.en} onChange={(e) => setName({ ...name, en: e.target.value })} />
          </Field>
          <Field label={`${t("reportName")} (ગુજરાતી)`}>
            <Input value={name.gu} onChange={(e) => setName({ ...name, gu: e.target.value })} />
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={name.shared} onChange={(e) => setName({ ...name, shared: e.target.checked })} />
            {t("sharedReport")}
          </label>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => setSaving(false)}>
              {t("cancel")}
            </Button>
            <Button type="submit" disabled={save.isPending}>
              {t("save")}
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}

function BuilderLoader() {
  const id = useSearchParams().get("id");
  const { t } = useI18n();
  const meta = useQuery<ReportMeta>({ queryKey: ["report-meta"], queryFn: () => api("/reports/meta") });
  const saved = useQuery<SavedReport>({ queryKey: ["report", id], queryFn: () => api(`/reports/saved/${id}`), enabled: !!id });
  if (meta.error || saved.error) return <Alert tone="danger">{errorText(meta.error ?? saved.error)}</Alert>;
  if (!meta.data || (id && !saved.data)) return <Spinner />;
  if (!meta.data.entities.length) return <Alert tone="warning">{t("noData")}</Alert>;
  return <Builder key={id ?? "new"} meta={meta.data} saved={id ? saved.data ?? null : null} />;
}

export default function ReportBuilderPage() {
  return (
    <Suspense fallback={<Spinner />}>
      <BuilderLoader />
    </Suspense>
  );
}
