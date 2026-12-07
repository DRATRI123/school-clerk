"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, CopyPlus, Archive, Play, Save } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { FormulaEditor } from "@/components/formula/formula-editor";
import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, CardHeader, Dialog, Field, Input, PageHeader, Select, Spinner, Tabs, Textarea } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { pick, useI18n } from "@/lib/i18n";
import { type CaseResult, fmtValue, label, type Pack, type PackDefinition } from "@/lib/pension";
import { useSession } from "@/lib/session";

function PackEditor() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const router = useRouter();
  const { can } = useSession();
  const id = useSearchParams().get("id");
  const q = useQuery<Pack>({ queryKey: ["rule-pack", id], queryFn: () => api(`/pension/packs/${id}`), enabled: !!id });
  const pack = q.data;

  const [draft, setDraft] = useState<PackDefinition | null>(null);
  const [loadedFor, setLoadedFor] = useState<unknown>(null);
  if (pack && pack !== loadedFor) {
    setLoadedFor(pack);
    setDraft(structuredClone(pack.definition));
  }
  const [tab, setTab] = useState<"parameters" | "rules" | "inputs" | "checklist" | "json">("parameters");
  const [json, setJson] = useState("");
  const [approveOpen, setApproveOpen] = useState(false);
  const [note, setNote] = useState("");
  const [empId, setEmpId] = useState("");
  const [tryInputs, setTryInputs] = useState<Record<string, string>>({ da_percent: "" });

  const onErr = (e: unknown) => {
    const d = e instanceof ApiError ? (e.details as { errors?: { field?: string; message?: string; msg?: string }[] }) : undefined;
    toast(d?.errors?.length ? `${errorText(e)}: ${d.errors.map((x) => `${x.field ?? ""} ${x.message ?? x.msg ?? ""}`).join("; ")}` : errorText(e), "danger");
  };
  const refresh = (p: Pack) => {
    qc.setQueryData(["rule-pack", id], p);
    qc.invalidateQueries({ queryKey: ["rule-packs"] });
    qc.invalidateQueries({ queryKey: ["pension-calendar"] });
  };
  const save = useMutation({
    mutationFn: () => api(`/pension/packs/${id}`, { method: "PATCH", body: { definition: draft, expected_version: pack?.version } }),
    onSuccess: (p) => {
      refresh(p);
      toast(t("saved"));
    },
    onError: onErr,
  });
  const approve = useMutation({
    mutationFn: () => api(`/pension/packs/${id}/approve`, { method: "POST", body: { note } }),
    onSuccess: (p) => {
      refresh(p);
      setApproveOpen(false);
    },
    onError: onErr,
  });
  const newVersion = useMutation({
    mutationFn: () => api(`/pension/packs/${id}/new-version`, { method: "POST" }),
    onSuccess: (p) => router.push(`/pension/pack/?id=${p.id}`),
    onError: onErr,
  });
  const retire = useMutation({ mutationFn: () => api(`/pension/packs/${id}/retire`, { method: "POST" }), onSuccess: refresh, onError: onErr });
  const employees = useQuery({ queryKey: ["employees-pick"], queryFn: () => api("/data/employees", { query: { limit: 100 } }) });
  const trial = useMutation<CaseResult>({
    mutationFn: () =>
      api(`/pension/packs/${id}/try`, {
        method: "POST",
        body: { employee_id: empId || undefined, inputs: Object.fromEntries(Object.entries(tryInputs).filter(([, v]) => v !== "")), definition: draft },
      }),
    onError: onErr,
  });

  if (!pack || !draft) return <Spinner />;
  const isDraft = pack.status === "draft";
  const editable = isDraft && can("pension.rules.manage");
  const dirty = JSON.stringify(draft) !== JSON.stringify(pack.definition);
  const upd = <K extends keyof PackDefinition>(k: K, i: number, patch: Partial<PackDefinition[K] extends (infer U)[] ? U : never>) =>
    setDraft((d) => (d ? { ...d, [k]: (d[k] as unknown[]).map((x, j) => (j === i ? { ...(x as object), ...patch } : x)) } : d));
  const known = [...draft.parameters, ...draft.inputs, ...draft.rules].map((x) => x.key).concat(["service.pending_entries", "service.non_qualifying_days", "case.retirement_type"]);

  return (
    <>
      <PageHeader
        title={pick(pack, "name", lang)}
        sub={`${pack.key} · ${t("version")} ${pack.pack_version} · ${pack.scheme} · ${pack.state} · ${fmtDate(pack.effective_from)}${pack.effective_to ? ` – ${fmtDate(pack.effective_to)}` : " →"}`}
        actions={
          <>
            <Badge tone={pack.status === "approved" ? "success" : pack.status === "draft" ? "warning" : "neutral"}>
              {pack.status === "approved" ? t("approved") : pack.status === "draft" ? t("draft") : pack.status}
            </Badge>
            {editable && (
              <Button onClick={() => save.mutate()} disabled={!dirty || save.isPending} data-testid="save-pack">
                <Save size={16} /> {t("save")}
              </Button>
            )}
            {isDraft && can("pension.rules.approve") && (
              <Button variant="secondary" onClick={() => setApproveOpen(true)} disabled={dirty} data-testid="approve-pack">
                <BadgeCheck size={16} /> {t("approvePack")}
              </Button>
            )}
            {!isDraft && can("pension.rules.manage") && (
              <Button variant="secondary" onClick={() => newVersion.mutate()}>
                <CopyPlus size={16} /> {t("newVersion")}
              </Button>
            )}
            {pack.status === "approved" && can("pension.rules.approve") && (
              <Button variant="ghost" onClick={() => retire.mutate()}>
                <Archive size={16} /> {t("retire")}
              </Button>
            )}
          </>
        }
      />
      <div className="mb-6 flex flex-col gap-2">
        {isDraft && <Alert tone="warning">{t("draftPackWarning")}</Alert>}
        {pack.status === "approved" && pack.approval_note && (
          <Alert>
            ✓ {t("approved")} {fmtDate(pack.approved_at)} — {pack.approval_note}
          </Alert>
        )}
        {(lang === "gu" ? draft.description_gu : draft.description_en) && <p className="text-sm text-muted">{lang === "gu" ? draft.description_gu : draft.description_en}</p>}
        {!!pack.analysis_errors?.length && (
          <Alert tone="danger">
            {pack.analysis_errors.map((e, i) => (
              <div key={i}>
                <code>{e.field}</code>: {e.message}
              </div>
            ))}
          </Alert>
        )}
      </div>

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_380px]">
        <Card className="p-5">
          <Tabs
            value={tab}
            onChange={(v) => {
              if (v === "json") setJson(JSON.stringify(draft, null, 2));
              setTab(v);
            }}
            tabs={[
              { id: "parameters", label: t("parameters") },
              { id: "rules", label: t("rules") },
              { id: "inputs", label: t("inputs") },
              { id: "checklist", label: t("checklist") },
              { id: "json", label: t("advancedJson") },
            ]}
          />
          {tab === "parameters" && (
            <table className="w-full text-sm">
              <tbody>
                {draft.parameters.map((p, i) => (
                  <tr key={p.key} className="border-t border-border align-top first:border-0">
                    <td className="py-2 pr-3">
                      <div>{label(p, lang)}</div>
                      <code className="text-xs text-muted">{p.key}</code>
                      {p.note && <div className="text-xs text-muted">{p.note}</div>}
                    </td>
                    <td className="w-40 py-2 pr-3">
                      {editable ? (
                        <Input value={String(p.value ?? "")} onChange={(e) => upd("parameters", i, { value: e.target.value })} data-testid={`param-${p.key}`} />
                      ) : (
                        <span className="tabular">{fmtValue(p.type, p.value, lang)}</span>
                      )}
                    </td>
                    <td className="w-64 py-2">
                      {editable ? (
                        <Input value={p.reference ?? ""} placeholder={t("reference")} onChange={(e) => upd("parameters", i, { reference: e.target.value || null })} />
                      ) : (
                        <span className={p.reference?.startsWith("VERIFY") ? "text-xs text-warning" : "text-xs text-muted"}>{p.reference}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {tab === "rules" && (
            <div className="flex flex-col gap-4">
              {draft.rules.map((r, i) => (
                <div key={r.key} className="rounded-lg border border-border p-3">
                  <div className="mb-1 flex flex-wrap items-center gap-2 text-sm">
                    <span className="font-medium">{label(r, lang)}</span>
                    <code className="text-xs text-muted">{r.key}</code>
                    {r.headline && <Badge tone="info">★</Badge>}
                    {r.reference && <span className="text-xs text-muted">{r.reference}</span>}
                  </div>
                  {editable ? (
                    <FormulaEditor value={r.formula} onChange={(v) => upd("rules", i, { formula: v })} knownFields={known} rows={2} />
                  ) : (
                    <code className="block whitespace-pre-wrap text-xs text-primary">= {r.formula}</code>
                  )}
                  {r.note && <p className="mt-1 text-xs text-muted">{r.note}</p>}
                </div>
              ))}
            </div>
          )}
          {tab === "inputs" && (
            <table className="w-full text-sm">
              <tbody>
                {draft.inputs.map((x) => (
                  <tr key={x.key} className="border-t border-border first:border-0">
                    <td className="py-2">
                      {label(x, lang)} {x.required && <span className="text-danger">*</span>}
                    </td>
                    <td className="py-2 text-xs text-muted">
                      <code>{x.key}</code> · {x.type}
                    </td>
                    <td className="py-2 text-xs text-muted">{x.source && `${x.source_mode ?? "prefill"}: ${x.source}`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {tab === "checklist" && (
            <table className="w-full text-sm">
              <tbody>
                {draft.checklist.map((x, i) => (
                  <tr key={x.key} className="border-t border-border first:border-0">
                    <td className="py-2 pr-3">{label(x, lang)}</td>
                    <td className="w-72 py-2">
                      {editable ? (
                        <Input className="font-mono" value={x.required_if ?? "TRUE"} onChange={(e) => upd("checklist", i, { required_if: e.target.value })} />
                      ) : (
                        <code className="text-xs text-muted">{x.required_if ?? "TRUE"}</code>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {tab === "json" && (
            <div className="flex flex-col gap-2">
              <Textarea rows={24} className="font-mono text-xs" value={json} readOnly={!editable} onChange={(e) => setJson(e.target.value)} spellCheck={false} />
              {editable && (
                <Button
                  variant="secondary"
                  className="self-start"
                  onClick={() => {
                    try {
                      setDraft(JSON.parse(json));
                      toast("OK");
                    } catch (e) {
                      toast(String(e), "danger");
                    }
                  }}
                >
                  {lang === "gu" ? "JSON લાગુ કરો" : "Apply JSON"}
                </Button>
              )}
            </div>
          )}
        </Card>

        <Card className="h-fit p-5 xl:sticky xl:top-20">
          <div className="mb-3 font-semibold">{t("tryPack")}</div>
          <div className="flex flex-col gap-3">
            <Select value={empId} onChange={(e) => setEmpId(e.target.value)}>
              <option value="">—</option>
              {(employees.data?.items ?? []).map((e: { id: string; name_gu?: string; name_en?: string; employee_code?: string }) => (
                <option key={e.id} value={e.id}>
                  {(lang === "gu" ? e.name_gu || e.name_en : e.name_en || e.name_gu) ?? ""} {e.employee_code && `(${e.employee_code})`}
                </option>
              ))}
            </Select>
            {draft.inputs
              .filter((x) => !(x.source && x.source_mode === "live"))
              .map((x) => (
                <Field key={x.key} label={label(x, lang)}>
                  <Input
                    type={x.type === "date" ? "date" : ["number", "decimal", "currency", "percentage"].includes(x.type) ? "number" : "text"}
                    step="any"
                    value={tryInputs[x.key] ?? ""}
                    onChange={(e) => setTryInputs((s) => ({ ...s, [x.key]: e.target.value }))}
                  />
                </Field>
              ))}
            <Button onClick={() => trial.mutate()} disabled={trial.isPending} data-testid="try-pack">
              {trial.isPending ? <Spinner /> : <Play size={16} />} {t("calculation")}
            </Button>
            {trial.data && (
              <div className="rounded-lg bg-surface-2 p-3 text-sm">
                {Object.entries(trial.data.errors).map(([k, es]) => (
                  <div key={k} className="text-xs text-danger">
                    {k}: {es.map((e) => e.message).join(", ")}
                  </div>
                ))}
                {draft.rules.map((r) => (
                  <div key={r.key} className="flex justify-between gap-2 py-0.5">
                    <span className={r.headline ? "font-medium" : "text-muted"}>{label(r, lang)}</span>
                    <span className="tabular">{fmtValue(r.type, trial.data!.values[r.key], lang)}</span>
                  </div>
                ))}
                <p className="mt-2 text-xs text-muted">{lang === "gu" ? trial.data.notice_gu : trial.data.notice_en}</p>
              </div>
            )}
          </div>
        </Card>
      </div>

      <Dialog open={approveOpen} onClose={() => setApproveOpen(false)} title={t("approvePack")}>
        <div className="flex flex-col gap-4">
          <Alert tone="warning">{t("draftPackWarning")}</Alert>
          <Field label={t("approvalNote")}>
            <Textarea rows={3} value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <Button onClick={() => approve.mutate()} disabled={note.trim().length < 5 || approve.isPending} data-testid="confirm-approve">
            <BadgeCheck size={16} /> {t("approvePack")}
          </Button>
        </div>
      </Dialog>
    </>
  );
}

export default function PackPage() {
  return (
    <Suspense fallback={<Spinner />}>
      <PackEditor />
    </Suspense>
  );
}
