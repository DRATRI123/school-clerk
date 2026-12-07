"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Archive, BadgeCheck, CopyPlus, Play, Save } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, CardHeader, Dialog, Field, Input, PageHeader, Select, Spinner, Tabs, Textarea } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { pick, useI18n } from "@/lib/i18n";
import { type Computed, headLabel, type HeadMeta, money, monthName, type SalaryPack, type SalaryPackDefinition } from "@/lib/salary";
import { useSession } from "@/lib/session";

type TryResult = Computed & { heads_meta: HeadMeta[]; notice_en: string; notice_gu: string };

function PackEditor() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const router = useRouter();
  const { can } = useSession();
  const id = useSearchParams().get("id");
  const q = useQuery<SalaryPack>({ queryKey: ["salary-pack", id], queryFn: () => api(`/salary/packs/${id}`), enabled: !!id });
  const pack = q.data;
  const [draft, setDraft] = useState<SalaryPackDefinition | null>(null);
  const [loadedFor, setLoadedFor] = useState<unknown>(null);
  if (pack?.definition && pack !== loadedFor) {
    setLoadedFor(pack);
    setDraft(structuredClone(pack.definition));
  }
  const [tab, setTab] = useState<"parameters" | "heads" | "json">("parameters");
  const [json, setJson] = useState("");
  const [approveOpen, setApproveOpen] = useState(false);
  const [note, setNote] = useState("");
  const now = new Date();
  const [trial, setTrial] = useState({ employee_id: "", year: String(now.getFullYear()), month: String(now.getMonth() + 1), city_class: "" });

  const onErr = (e: unknown) => {
    const d = e instanceof ApiError ? (e.details as { errors?: { field?: string; message?: string; msg?: string }[] }) : undefined;
    toast(d?.errors?.length ? `${errorText(e)}: ${d.errors.map((x) => `${x.field ?? ""} ${x.message ?? x.msg ?? ""}`).join("; ")}` : errorText(e), "danger");
  };
  const refresh = (p: SalaryPack) => {
    qc.setQueryData(["salary-pack", id], p);
    qc.invalidateQueries({ queryKey: ["salary-packs"] });
  };
  const save = useMutation({
    mutationFn: () => api(`/salary/packs/${id}`, { method: "PATCH", body: { definition: draft, expected_version: pack?.version } }),
    onSuccess: (p) => (refresh(p), toast(t("saved"))),
    onError: onErr,
  });
  const approve = useMutation({
    mutationFn: () => api(`/salary/packs/${id}/approve`, { method: "POST", body: { note } }),
    onSuccess: (p) => (refresh(p), setApproveOpen(false)),
    onError: onErr,
  });
  const newVersion = useMutation({
    mutationFn: () => api(`/salary/packs/${id}/new-version`, { method: "POST" }),
    onSuccess: (p) => router.push(`/salary/pack/?id=${p.id}`),
    onError: onErr,
  });
  const retire = useMutation({ mutationFn: () => api(`/salary/packs/${id}/retire`, { method: "POST" }), onSuccess: refresh, onError: onErr });
  const employees = useQuery<{ items: { id: string; name_en: string; name_gu: string | null }[] }>({
    queryKey: ["employees-pick"],
    queryFn: () => api("/data/employees", { query: { limit: 100 } }),
  });
  const tryIt = useMutation<TryResult>({
    mutationFn: () =>
      api(`/salary/packs/${id}/try`, {
        method: "POST",
        body: { employee_id: trial.employee_id, year: Number(trial.year), month: Number(trial.month), city_class: trial.city_class || undefined, definition: draft },
      }),
    onError: onErr,
  });

  if (q.error) return <Alert tone="danger">{errorText(q.error)}</Alert>;
  if (!pack || !draft) return <Spinner />;
  const isDraft = pack.status === "draft";
  const editable = isDraft && can("salary.rules.manage");
  const dirty = JSON.stringify(draft) !== JSON.stringify(pack.definition);
  const setParam = (i: number, value: string) => setDraft((d) => (d ? { ...d, parameters: d.parameters.map((p, j) => (j === i ? { ...p, value } : p)) } : d));
  const setHead = (i: number, patch: Record<string, unknown>) => setDraft((d) => (d ? { ...d, heads: d.heads.map((h, j) => (j === i ? { ...h, ...patch } : h)) } : d));

  return (
    <>
      <PageHeader
        title={pick(pack, "name", lang)}
        sub={`${pack.key} · ${t("version")} ${pack.pack_version} · ${pack.state} · ${fmtDate(pack.effective_from)}${pack.effective_to ? ` – ${fmtDate(pack.effective_to)}` : " →"}`}
        actions={
          <>
            <Badge tone={pack.status === "approved" ? "success" : isDraft ? "warning" : "neutral"}>
              {pack.status === "approved" ? t("approved") : isDraft ? t("draft") : pack.status}
            </Badge>
            {editable && (
              <Button onClick={() => save.mutate()} disabled={!dirty || save.isPending} data-testid="save-salary-pack">
                <Save size={16} /> {t("save")}
              </Button>
            )}
            {isDraft && can("salary.rules.manage") && (
              <Button variant="secondary" onClick={() => setApproveOpen(true)} disabled={dirty} data-testid="approve-salary-pack">
                <BadgeCheck size={16} /> {t("approvePack")}
              </Button>
            )}
            {!isDraft && can("salary.rules.manage") && (
              <Button variant="secondary" onClick={() => newVersion.mutate()}>
                <CopyPlus size={16} /> {t("newVersion")}
              </Button>
            )}
            {pack.status === "approved" && can("salary.rules.manage") && (
              <Button variant="ghost" onClick={() => retire.mutate()}>
                <Archive size={16} /> {t("retire")}
              </Button>
            )}
          </>
        }
      />
      <div className="mb-4 flex flex-col gap-3">
        {isDraft && <Alert tone="warning">{t("draftPackWarning")}</Alert>}
        {(lang === "gu" ? draft.description_gu : draft.description_en) && <Alert>{lang === "gu" ? draft.description_gu : draft.description_en}</Alert>}
        {!!pack.analysis_errors?.length && (
          <Alert tone="danger">
            {pack.analysis_errors.map((e, i) => (
              <div key={i}>
                {e.field}: {e.message}
              </div>
            ))}
          </Alert>
        )}
      </div>
      <div className="grid gap-4 xl:grid-cols-[1fr_380px]">
        <div>
          <Tabs
            value={tab}
            onChange={(v) => {
              if (v === "json") setJson(JSON.stringify(draft, null, 2));
              setTab(v);
            }}
            tabs={[
              { id: "parameters", label: t("parameters") },
              { id: "heads", label: `${t("earnings")} / ${t("deductions")}` },
              { id: "json", label: t("advancedJson") },
            ]}
          />
          {tab === "parameters" && (
            <Card>
              <table className="w-full text-sm">
                <tbody>
                  {draft.parameters.map((p, i) => (
                    <tr key={p.key} className="border-t border-border first:border-0">
                      <td className="px-5 py-2">
                        <div className="font-medium">{pick(p, "label", lang)}</div>
                        <div className="text-xs text-muted">
                          {p.key}
                          {p.reference && <span className={p.reference.includes("VERIFY") ? "ml-2 text-danger" : "ml-2"}>{p.reference}</span>}
                        </div>
                      </td>
                      <td className="w-40 px-5">
                        <Input value={String(p.value ?? "")} disabled={!editable} onChange={(e) => setParam(i, e.target.value)} aria-label={p.key} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
          )}
          {tab === "heads" && (
            <Card>
              <table className="w-full text-sm">
                <tbody>
                  {draft.heads.map((h, i) => (
                    <tr key={h.key} className="border-t border-border align-top first:border-0">
                      <td className="w-48 px-5 py-2">
                        <div className="font-medium">{pick(h, "label", lang)}</div>
                        <div className="text-xs text-muted">
                          {h.key} · {h.kind === "earning" ? t("earnings") : h.kind === "deduction" ? t("deductions") : t("employerContribution")}
                          {h.manual ? " · manual" : ""}
                        </div>
                      </td>
                      <td className="px-2 py-2">
                        <Textarea rows={2} className="font-mono text-xs" value={h.formula ?? ""} disabled={!editable} onChange={(e) => setHead(i, { formula: e.target.value })} aria-label={`${h.key} formula`} />
                      </td>
                      <td className="w-44 px-5 py-2">
                        <div className="flex gap-1">
                          <Select
                            value={h.rounding?.mode ?? "nearest"}
                            disabled={!editable}
                            onChange={(e) => setHead(i, { rounding: { ...(h.rounding ?? { to: 1 }), mode: e.target.value } })}
                            aria-label={`${h.key} rounding`}
                          >
                            {["nearest", "up", "down", "none"].map((m) => (
                              <option key={m}>{m}</option>
                            ))}
                          </Select>
                          <Input
                            className="w-16"
                            value={String(h.rounding?.to ?? 1)}
                            disabled={!editable}
                            onChange={(e) => setHead(i, { rounding: { ...(h.rounding ?? { mode: "nearest" }), to: e.target.value } })}
                            aria-label={`${h.key} rounding to`}
                          />
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Card>
          )}
          {tab === "json" && (
            <div className="flex flex-col gap-2">
              <Textarea rows={24} className="font-mono text-xs" value={json} disabled={!editable} onChange={(e) => setJson(e.target.value)} />
              {editable && (
                <Button
                  variant="secondary"
                  onClick={() => {
                    try {
                      setDraft(JSON.parse(json));
                    } catch (e) {
                      toast(String(e), "danger");
                    }
                  }}
                >
                  {t("save")} JSON → {t("preview")}
                </Button>
              )}
            </div>
          )}
        </div>
        <Card className="h-fit">
          <CardHeader title={t("tryPack")} />
          <div className="flex flex-col gap-3 p-5">
            <Field label={t("employee")}>
              <Select value={trial.employee_id} onChange={(e) => setTrial((x) => ({ ...x, employee_id: e.target.value }))}>
                <option value="">—</option>
                {employees.data?.items.map((e) => (
                  <option key={e.id} value={e.id}>
                    {pick(e, "name", lang)}
                  </option>
                ))}
              </Select>
            </Field>
            <div className="grid grid-cols-3 gap-2">
              <Input value={trial.year} onChange={(e) => setTrial((x) => ({ ...x, year: e.target.value }))} aria-label={t("year")} />
              <Select value={trial.month} onChange={(e) => setTrial((x) => ({ ...x, month: e.target.value }))} aria-label={t("month")}>
                {Array.from({ length: 12 }, (_, i) => (
                  <option key={i} value={i + 1}>
                    {monthName(i + 1, lang)}
                  </option>
                ))}
              </Select>
              <Select value={trial.city_class} onChange={(e) => setTrial((x) => ({ ...x, city_class: e.target.value }))} aria-label={t("cityClass")}>
                <option value="">—</option>
                {["X", "Y", "Z"].map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </Select>
            </div>
            <Button onClick={() => tryIt.mutate()} disabled={!trial.employee_id || tryIt.isPending}>
              <Play size={16} /> {t("tryPack")}
            </Button>
            {tryIt.data && (
              <>
                <table className="w-full text-sm">
                  <tbody>
                    {tryIt.data.heads_meta.map((h) => (
                      <tr key={h.key} className="border-t border-border">
                        <td className="py-1">{headLabel(h, lang)}</td>
                        <td className="text-right tabular">{money(tryIt.data.heads[h.key])}</td>
                      </tr>
                    ))}
                    <tr className="border-t-2 border-border font-semibold">
                      <td className="py-1">{t("netPay")}</td>
                      <td className="text-right tabular">{money(tryIt.data.totals.net)}</td>
                    </tr>
                  </tbody>
                </table>
                {!tryIt.data.ok && <Alert tone="danger">{JSON.stringify(tryIt.data.errors ?? tryIt.data.analysis_errors)}</Alert>}
                <p className="text-xs text-muted">{lang === "gu" ? tryIt.data.notice_gu : tryIt.data.notice_en}</p>
              </>
            )}
          </div>
        </Card>
      </div>
      <Dialog open={approveOpen} onClose={() => setApproveOpen(false)} title={t("approvePack")}>
        <div className="flex flex-col gap-3">
          <Field label={t("approvalNote")}>
            <Textarea rows={3} value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <Button onClick={() => approve.mutate()} disabled={note.trim().length < 5 || approve.isPending}>
            {t("approvePack")}
          </Button>
        </div>
      </Dialog>
    </>
  );
}

export default function SalaryPackPage() {
  return (
    <Suspense fallback={<Spinner />}>
      <PackEditor />
    </Suspense>
  );
}
