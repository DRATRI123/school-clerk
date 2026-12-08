"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, ChevronDown, ChevronRight, Download, PencilLine, RotateCcw, Save } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Fragment, Suspense, useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { useWorkflowRecords, WorkflowStatus } from "@/components/workflow-status";
import { Alert, Badge, Button, Card, CardHeader, cn, Dialog, Empty, Field, Input, PageHeader, Select, Spinner, Textarea } from "@/components/ui";
import { ApiError, api, download } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { pick, useI18n } from "@/lib/i18n";
import { fmtValue, label, type PensionCase, RETIREMENT_TYPES, type Rule } from "@/lib/pension";
import { useSession } from "@/lib/session";

function inputType(t: string) {
  return t === "date" ? "date" : ["number", "decimal", "currency", "percentage"].includes(t) ? "number" : "text";
}

function Worksheet() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const { can } = useSession();
  const id = useSearchParams().get("id");
  const key = ["pension-case", id];
  const q = useQuery<PensionCase>({ queryKey: key, queryFn: () => api(`/pension/cases/${id}`), enabled: !!id });
  const c = q.data;

  const [edits, setEdits] = useState<Record<string, string>>({});
  const [overrideRule, setOverrideRule] = useState<Rule | null>(null);
  const [ovValue, setOvValue] = useState("");
  const [ovReason, setOvReason] = useState("");
  const [reopenOpen, setReopenOpen] = useState(false);
  const [reopenReason, setReopenReason] = useState("");
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [tplId, setTplId] = useState("");

  const set = (data: PensionCase) => qc.setQueryData(key, data);
  const onErr = (e: unknown) => {
    const details = e instanceof ApiError ? (e.details as { missing?: string[] } | undefined) : undefined;
    toast(details?.missing ? `${errorText(e)}: ${details.missing.length}` : errorText(e), "danger");
  };
  const patch = useMutation({
    mutationFn: (body: Record<string, unknown>) => api(`/pension/cases/${id}`, { method: "PATCH", body: { ...body, expected_version: c?.version } }),
    onSuccess: (d) => {
      set(d);
      setEdits({});
      qc.invalidateQueries({ queryKey: ["pension-calendar"] });
    },
    onError: onErr,
  });
  const override = useMutation({
    mutationFn: (body: { key: string; value: unknown; reason?: string }) => api(`/pension/cases/${id}/override`, { method: "POST", body }),
    onSuccess: (d) => {
      set(d);
      setOverrideRule(null);
      toast(t("saved"));
    },
    onError: onErr,
  });
  const verify = useMutation({ mutationFn: () => api(`/pension/cases/${id}/verify`, { method: "POST" }), onSuccess: set, onError: onErr });
  const wf = useWorkflowRecords("pension_case");
  const reopen = useMutation({
    mutationFn: () => api(`/pension/cases/${id}/reopen`, { method: "POST", body: { reason: reopenReason } }),
    onSuccess: (d) => {
      set(d);
      setReopenOpen(false);
    },
    onError: onErr,
  });
  const templates = useQuery<{ items: { id: string; name_en: string; name_gu: string | null; kind: string }[] }>({
    queryKey: ["templates"],
    queryFn: () => api("/data/document-templates", { query: { limit: 200 } }),
    enabled: can("document.generate"),
  });
  const generate = useMutation({
    mutationFn: async () => {
      const tpl = templates.data?.items.find((x) => x.id === tplId);
      const fmt = tpl?.kind === "html" ? "pdf" : "docx";
      const r = await api("/documents/generate", { method: "POST", body: { template_id: tplId, format: fmt, pension_case_id: id } });
      await download(`/documents/generated/${r.id}/download`, undefined, `${tpl?.name_en ?? "pension"}.${fmt}`);
    },
    onError: onErr,
  });

  if (!id) return <Empty>—</Empty>;
  if (q.isLoading || !c) return q.error ? <Alert tone="danger">{errorText(q.error)}</Alert> : <Spinner />;

  const def = c.pack.definition;
  const r = c.result;
  const locked = c.status === "verified";
  const editable = !locked && can("pension.write");
  const name = (lang === "gu" ? c.employee.name_gu || c.employee.name_en : c.employee.name_en || c.employee.name_gu) ?? "";
  const traceOf = (k: string) => r.trace?.find((x) => x.field === k && x.formula);
  const errs = (k: string) => r.errors?.[k] ?? [];
  const dirty = Object.keys(edits).length > 0;

  return (
    <>
      <PageHeader
        title={`${t("pension")} · ${name}`}
        sub={[c.employee.employee_code, c.employee.designation, `${pick(c.pack, "name", lang)} (v${c.pack.version})`].filter(Boolean).join(" · ")}
        actions={
          <>
            <Badge tone={locked ? "success" : "warning"}>{locked ? t("verified") : t("draft")}</Badge>
            {locked && c.verified_at && <span className="text-xs text-muted">{fmtDate(c.verified_at)}</span>}
            <WorkflowStatus entity="pension_case" recordId={c.id} info={wf.records[c.id]} required={wf.required} pending={!locked} />
            {!locked && can("pension.verify") && !wf.required && (
              <Button onClick={() => verify.mutate()} disabled={verify.isPending || dirty} data-testid="verify">
                <CheckCircle2 size={16} /> {t("verify")}
              </Button>
            )}
            {locked && can("pension.verify") && (
              <Button variant="secondary" onClick={() => setReopenOpen(true)}>
                <RotateCcw size={16} /> {t("reopen")}
              </Button>
            )}
          </>
        }
      />
      <div className="mb-6 flex flex-col gap-2">
        <Alert tone="warning">{lang === "gu" ? r.notice_gu : r.notice_en}</Alert>
        {wf.required && !locked && <Alert tone="info">{t("wfiRequired")}</Alert>}
        {(def.disclaimer_en || def.disclaimer_gu) && <Alert tone="warning">{lang === "gu" ? def.disclaimer_gu || def.disclaimer_en : def.disclaimer_en}</Alert>}
        {r.analysis_errors?.length > 0 && (
          <Alert tone="danger">
            {r.analysis_errors.map((e, i) => (
              <div key={i}>
                <code>{e.field}</code>: {e.message}
              </div>
            ))}
          </Alert>
        )}
      </div>

      {/* headline figures */}
      <div className="mb-6 grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-4" data-testid="headline">
        {def.rules
          .filter((x) => x.headline)
          .map((x) => (
            <Card key={x.key} className="p-4">
              <div className="flex items-center gap-1 text-xs text-muted">
                {label(x, lang)}
                {c.overrides[x.key] && <Badge tone="warning">{t("overridden")}</Badge>}
              </div>
              <div className={cn("mt-1 text-xl font-semibold tabular", errs(x.key).length && "text-danger")} data-testid={`value-${x.key}`}>
                {fmtValue(x.type, r.values[x.key], lang)}
              </div>
            </Card>
          ))}
      </div>

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_380px]">
        <div className="flex flex-col gap-6">
          {/* calculation */}
          <Card>
            <CardHeader title={t("calculation")} sub={`${pick(c.pack, "name", lang)} · ${t("version")} ${c.pack.version}`} />
            <table className="w-full text-sm">
              <tbody>
                {def.rules.map((x) => {
                  const ov = c.overrides[x.key];
                  const tr = traceOf(x.key);
                  return (
                    <Fragment key={x.key}>
                      <tr className="border-t border-border first:border-0">
                        <td className="w-8 pl-3">
                          <button
                            type="button"
                            className="rounded p-1 text-muted hover:bg-surface-2"
                            aria-label="Formula"
                            onClick={() => setOpen((o) => ({ ...o, [x.key]: !o[x.key] }))}
                          >
                            {open[x.key] ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                          </button>
                        </td>
                        <td className="py-2 pr-2">
                          <div className={cn(x.headline && "font-medium")}>{label(x, lang)}</div>
                          {ov && (
                            <div className="text-xs text-warning">
                              {t("overridden")}: {ov.reason}
                            </div>
                          )}
                          {errs(x.key).map((e, i) => (
                            <div key={i} className="text-xs text-danger">
                              {e.message}
                            </div>
                          ))}
                        </td>
                        <td className="whitespace-nowrap px-2 text-right tabular" data-testid={`row-${x.key}`}>
                          {fmtValue(x.type, r.values[x.key], lang)}
                        </td>
                        <td className="w-24 pr-3 text-right">
                          {editable && x.overridable !== false && (
                            <Button
                              size="sm"
                              variant="ghost"
                              aria-label={t("override")}
                              title={t("override")}
                              onClick={() => {
                                setOverrideRule(x);
                                setOvValue(ov ? String(ov.value) : String(r.values[x.key] ?? ""));
                                setOvReason(ov?.reason ?? "");
                              }}
                            >
                              <PencilLine size={14} />
                            </Button>
                          )}
                        </td>
                      </tr>
                      {open[x.key] && (
                        <tr className="bg-surface-2/60">
                          <td />
                          <td colSpan={3} className="px-2 pb-3 pt-1 text-xs">
                            <code className="block whitespace-pre-wrap text-primary">= {x.formula}</code>
                            {tr?.inputs && (
                              <div className="mt-1 text-muted">
                                {Object.entries(tr.inputs)
                                  .map(([k, v]) => `${k} = ${v ?? "—"}`)
                                  .join(" · ")}
                              </div>
                            )}
                            {(x.reference || x.note) && (
                              <div className="mt-1 text-muted">
                                {x.reference && (
                                  <>
                                    {t("reference")}: {x.reference}.{" "}
                                  </>
                                )}
                                {x.note}
                              </div>
                            )}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </Card>

          {/* parameters */}
          <Card>
            <CardHeader title={t("parameters")} sub={def.references.map((x) => x.code).join(" · ")} />
            <table className="w-full text-sm">
              <tbody>
                {def.parameters.map((p) => (
                  <tr key={p.key} className="border-t border-border first:border-0">
                    <td className="px-5 py-2">{label(p, lang)}</td>
                    <td className="px-2 text-right tabular">{fmtValue(p.type, p.value, lang)}</td>
                    <td className="px-5 text-xs text-muted">{p.reference}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </div>

        <div className="flex flex-col gap-6">
          {/* inputs */}
          <Card>
            <CardHeader
              title={t("inputs")}
              actions={
                editable && (
                  <Button size="sm" onClick={() => patch.mutate({ inputs: { ...c.inputs, ...edits } })} disabled={!dirty || patch.isPending} data-testid="save-inputs">
                    {patch.isPending ? <Spinner /> : <Save size={14} />} {t("save")}
                  </Button>
                )
              }
            />
            <div className="flex flex-col gap-3 p-5">
              <Field label={t("retirementType")}>
                <Select value={c.retirement_type} disabled={!editable} onChange={(e) => patch.mutate({ retirement_type: e.target.value })}>
                  {RETIREMENT_TYPES.map((x) => (
                    <option key={x.value} value={x.value}>
                      {lang === "gu" ? x.gu : x.en}
                    </option>
                  ))}
                </Select>
              </Field>
              {def.inputs.map((i) => {
                const live = i.source && i.source_mode === "live";
                const own = edits[i.key] ?? (c.inputs[i.key] as string | undefined) ?? "";
                return (
                  <Field
                    key={i.key}
                    label={`${label(i, lang)}${i.required ? " *" : ""}`}
                    hint={
                      i.source
                        ? `${live ? "live" : "auto"}: ${i.source}${!live && own === "" && r.values[i.key] != null ? ` → ${fmtValue(i.type, r.values[i.key], lang)}` : ""}`
                        : undefined
                    }
                    error={errs(i.key)[0]?.message}
                  >
                    {live ? (
                      <div className="flex h-10 items-center rounded-lg border border-dashed border-border bg-surface-2 px-3 text-sm tabular">
                        {fmtValue(i.type, r.values[i.key], lang)}
                      </div>
                    ) : (
                      <Input
                        type={inputType(i.type)}
                        step="any"
                        disabled={!editable}
                        value={own}
                        placeholder={r.values[i.key] != null ? String(r.values[i.key]) : ""}
                        onChange={(e) => setEdits((s) => ({ ...s, [i.key]: e.target.value }))}
                        data-testid={`input-${i.key}`}
                      />
                    )}
                  </Field>
                );
              })}
            </div>
          </Card>

          {/* checklist */}
          <Card>
            <CardHeader
              title={t("checklist")}
              actions={r.missing_documents.length ? <Badge tone="danger">{`${r.missing_documents.length} ${t("missingDocs")}`}</Badge> : <Badge tone="success">✓</Badge>}
            />
            <ul className="divide-y divide-border">
              {r.checklist.map((d) => (
                <li key={d.key} className={cn("flex items-start gap-3 px-5 py-2 text-sm", !d.required && "opacity-60")}>
                  <input
                    type="checkbox"
                    className="mt-1"
                    checked={d.received}
                    disabled={!editable || patch.isPending}
                    aria-label={label(d, lang)}
                    onChange={(e) => patch.mutate({ checklist: { ...c.checklist, [d.key]: { ...(c.checklist[d.key] ?? {}), received: e.target.checked } } })}
                  />
                  <span className="flex-1">{label(d, lang)}</span>
                  <Badge tone={d.required ? (d.received ? "success" : "danger") : "neutral"}>
                    {d.required ? (d.received ? t("received") : t("requiredDoc")) : t("notRequired")}
                  </Badge>
                </li>
              ))}
            </ul>
          </Card>

          {r.non_qualifying_periods?.length > 0 && (
            <Card>
              <CardHeader title={t("nonQualifying")} />
              <ul className="divide-y divide-border text-sm">
                {r.non_qualifying_periods.map((p, i) => (
                  <li key={i} className="flex justify-between px-5 py-2">
                    <span>{p.event_type}</span>
                    <span className="tabular">
                      {fmtDate(p.from)} – {fmtDate(p.to)} · {p.days}
                    </span>
                  </li>
                ))}
              </ul>
            </Card>
          )}

          {can("document.generate") && (
            <Card>
              <CardHeader title={t("generate")} sub="{{pension.pension}} · {{pension.retirement_gratuity|words}}" />
              <div className="flex gap-2 p-5">
                <Select value={tplId} onChange={(e) => setTplId(e.target.value)}>
                  <option value="">—</option>
                  {(templates.data?.items ?? []).map((x) => (
                    <option key={x.id} value={x.id}>
                      {pick(x, "name", lang)}
                    </option>
                  ))}
                </Select>
                <Button onClick={() => generate.mutate()} disabled={!tplId || generate.isPending}>
                  <Download size={16} />
                </Button>
              </div>
            </Card>
          )}
          <Link href={`/employees/view/?id=${c.employee_id}`} className="text-sm text-primary hover:underline">
            {t("serviceBook")} →
          </Link>
        </div>
      </div>

      <Dialog open={!!overrideRule} onClose={() => setOverrideRule(null)} title={`${t("override")}: ${overrideRule ? label(overrideRule, lang) : ""}`}>
        {overrideRule && (
          <form
            className="flex flex-col gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              override.mutate({ key: overrideRule.key, value: ovValue, reason: ovReason });
            }}
          >
            <Alert tone="warning">{lang === "gu" ? "હાથથી બદલેલી કિંમત અને કારણ ઓડિટ લોગમાં નોંધાય છે." : "The value and reason are recorded in the audit log."}</Alert>
            <Field label={label(overrideRule, lang)}>
              <Input type={inputType(overrideRule.type)} step="any" value={ovValue} onChange={(e) => setOvValue(e.target.value)} required />
            </Field>
            <Field label={t("reason")}>
              <Textarea rows={2} value={ovReason} onChange={(e) => setOvReason(e.target.value)} required minLength={5} />
            </Field>
            <div className="flex justify-between gap-2">
              {c.overrides[overrideRule.key] ? (
                <Button type="button" variant="ghost" onClick={() => override.mutate({ key: overrideRule.key, value: null })}>
                  {t("removeOverride")}
                </Button>
              ) : (
                <span />
              )}
              <Button type="submit" disabled={override.isPending || ovReason.trim().length < 5}>
                {t("save")}
              </Button>
            </div>
          </form>
        )}
      </Dialog>

      <Dialog open={reopenOpen} onClose={() => setReopenOpen(false)} title={t("reopen")}>
        <div className="flex flex-col gap-4">
          <Field label={t("reason")}>
            <Textarea rows={2} value={reopenReason} onChange={(e) => setReopenReason(e.target.value)} />
          </Field>
          <Button onClick={() => reopen.mutate()} disabled={reopenReason.trim().length < 5 || reopen.isPending}>
            {t("reopen")}
          </Button>
        </div>
      </Dialog>
    </>
  );
}

export default function CasePage() {
  return (
    <Suspense fallback={<Spinner />}>
      <Worksheet />
    </Suspense>
  );
}
