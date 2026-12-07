"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, BadgeCheck, CopyPlus, Plus, Save, Trash2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, CardHeader, Dialog, Empty, Field, Input, PageHeader, Select, Spinner, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { pick, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import { DEF_TONE, type WfAction, type WfDefinition, type WfMeta, type WfStep } from "@/lib/workflow";

const ALL_ACTIONS: WfAction[] = ["approve", "reject", "return", "comment"];

const blankStep = (n: number): WfStep => ({
  key: `step_${n}`,
  name_en: "",
  name_gu: "",
  role: "headmaster",
  same_school: false,
  actions: [...ALL_ACTIONS],
  condition: "",
  sla_days: null,
});

function Editor({ def, meta }: { def: WfDefinition | null; meta: WfMeta }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const router = useRouter();
  const { can } = useSession();
  const [key, setKey] = useState(def?.key ?? "");
  const [entity, setEntity] = useState(def?.entity ?? meta.entities[0]?.key ?? "");
  const [nameEn, setNameEn] = useState(def?.name_en ?? "");
  const [nameGu, setNameGu] = useState(def?.name_gu ?? "");
  const [descEn, setDescEn] = useState(def?.definition.description_en ?? "");
  const [steps, setSteps] = useState<WfStep[]>(def?.definition.steps ?? [blankStep(1)]);
  const [approving, setApproving] = useState(false);
  const [note, setNote] = useState("");
  const editable = can("workflow.manage") && (!def || def.status === "draft");
  const target = meta.entities.find((e) => e.key === entity);

  const setStep = (i: number, patch: Partial<WfStep>) => setSteps(steps.map((s, j) => (j === i ? { ...s, ...patch } : s)));
  const payload = () => ({
    description_en: descEn || null,
    description_gu: def?.definition.description_gu ?? null,
    steps: steps.map((s) => ({
      ...s,
      name_gu: s.name_gu || null,
      condition: s.condition?.trim() || null,
      sla_days: s.sla_days === null || s.sla_days === undefined || Number.isNaN(s.sla_days) ? null : s.sla_days,
    })),
  });
  const done = (d: WfDefinition) => {
    qc.invalidateQueries({ queryKey: ["workflow-defs"] });
    qc.invalidateQueries({ queryKey: ["workflow-def", d.id] });
    router.replace(`/workflow/definition/?id=${d.id}`);
  };
  const save = useMutation({
    mutationFn: (): Promise<WfDefinition> =>
      def
        ? api(`/workflow/definitions/${def.id}`, {
            method: "PATCH",
            body: { name_en: nameEn, name_gu: nameGu || null, definition: payload(), expected_version: def.version },
          })
        : api("/workflow/definitions", { method: "POST", body: { key, entity, name_en: nameEn, name_gu: nameGu || null, definition: payload() } }),
    onSuccess: (d) => (toast(t("save")), done(d)),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const approve = useMutation({
    mutationFn: (): Promise<WfDefinition> => api(`/workflow/definitions/${def!.id}/approve`, { method: "POST", body: { note } }),
    onSuccess: (d) => (setApproving(false), toast(t("approved")), done(d)),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const newVersion = useMutation({
    mutationFn: (): Promise<WfDefinition> => api(`/workflow/definitions/${def!.id}/new-version`, { method: "POST" }),
    onSuccess: done,
    onError: (e) => toast(errorText(e), "danger"),
  });

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title={def ? pick(def, "name", lang) : t("wfNew")}
        sub={def ? `${def.key} · ${t("wfVersion")} ${def.def_version}` : undefined}
        actions={
          <>
            <Link href="/workflow/" className="inline-flex items-center gap-1 text-sm text-muted hover:text-foreground">
              <ArrowLeft size={14} /> {t("workflow")}
            </Link>
            {def && <Badge tone={DEF_TONE[def.status]}>{t(def.status === "retired" ? "wfRetired" : def.status)}</Badge>}
            {editable && (
              <Button onClick={() => save.mutate()} disabled={save.isPending || !nameEn || !key}>
                <Save size={16} /> {t("save")}
              </Button>
            )}
            {def?.status === "draft" && can("workflow.manage") && (
              <Button variant="secondary" onClick={() => setApproving(true)}>
                <BadgeCheck size={16} /> {t("wfApproveDef")}
              </Button>
            )}
            {def && def.status !== "draft" && can("workflow.manage") && (
              <Button variant="secondary" onClick={() => newVersion.mutate()} disabled={newVersion.isPending}>
                <CopyPlus size={16} /> {t("wfNewVersion")}
              </Button>
            )}
          </>
        }
      />
      {def && def.status !== "draft" && <Alert>{t("wfFrozen")}</Alert>}
      {target && !target.has_hook && <Alert tone="warning">{t("wfNoHook")}</Alert>}
      <Card className="grid gap-4 p-5 md:grid-cols-2">
        <Field label={t("wfKey")}>
          <Input value={key} onChange={(e) => setKey(e.target.value)} disabled={!!def} placeholder="leave_approval" />
        </Field>
        <Field label={t("wfAppliesTo")}>
          <Select value={entity} onChange={(e) => setEntity(e.target.value)} disabled={!!def}>
            {meta.entities.map((e) => (
              <option key={e.key} value={e.key}>
                {lang === "gu" ? e.label_gu : e.label_en}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("wfNameEn")}>
          <Input value={nameEn} onChange={(e) => setNameEn(e.target.value)} disabled={!editable} />
        </Field>
        <Field label={t("wfNameGu")}>
          <Input value={nameGu} onChange={(e) => setNameGu(e.target.value)} disabled={!editable} />
        </Field>
        <Field label={t("wfDetails")} className="md:col-span-2">
          <Textarea rows={2} value={descEn} onChange={(e) => setDescEn(e.target.value)} disabled={!editable} />
        </Field>
      </Card>
      <Card>
        <CardHeader
          title={t("wfSteps")}
          sub={t("wfConditionHint")}
          actions={
            editable && (
              <Button size="sm" variant="secondary" onClick={() => setSteps([...steps, blankStep(steps.length + 1)])}>
                <Plus size={14} /> {t("wfAddStep")}
              </Button>
            )
          }
        />
        {!steps.length ? (
          <Empty>{t("noData")}</Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm" data-testid="wf-steps">
              <thead className="text-left text-xs text-muted">
                <tr>
                  <th className="px-3 py-2">#</th>
                  <th className="px-2">{t("wfKey")}</th>
                  <th className="px-2">{t("wfNameEn")} / {t("wfNameGu")}</th>
                  <th className="px-2">{t("wfRole")}</th>
                  <th className="px-2">{t("wfAllowed")}</th>
                  <th className="px-2">{t("wfCondition")}</th>
                  <th className="px-2">{t("wfSla")}</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {steps.map((s, i) => (
                  <tr key={i} className="border-t border-border align-top">
                    <td className="px-3 py-2 tabular">{i + 1}</td>
                    <td className="px-2 py-2">
                      <Input value={s.key} onChange={(e) => setStep(i, { key: e.target.value })} disabled={!editable} className="w-32" />
                    </td>
                    <td className="px-2 py-2">
                      <Input value={s.name_en} onChange={(e) => setStep(i, { name_en: e.target.value })} disabled={!editable} className="mb-1 w-48" />
                      <Input value={s.name_gu ?? ""} onChange={(e) => setStep(i, { name_gu: e.target.value })} disabled={!editable} className="w-48" />
                    </td>
                    <td className="px-2 py-2">
                      <Select value={s.role} onChange={(e) => setStep(i, { role: e.target.value })} disabled={!editable} className="w-40">
                        {meta.roles.map((r) => (
                          <option key={r.key} value={r.key}>
                            {pick(r, "name", lang)}
                          </option>
                        ))}
                      </Select>
                      <label className="mt-1 flex items-center gap-1 text-xs">
                        <input
                          type="checkbox"
                          checked={!!s.same_school}
                          onChange={(e) => setStep(i, { same_school: e.target.checked })}
                          disabled={!editable}
                        />
                        {t("wfSameSchool")}
                      </label>
                    </td>
                    <td className="px-2 py-2">
                      {ALL_ACTIONS.map((a) => (
                        <label key={a} className="flex items-center gap-1 text-xs">
                          <input
                            type="checkbox"
                            checked={s.actions.includes(a)}
                            disabled={!editable || a === "approve"}
                            onChange={(e) =>
                              setStep(i, { actions: e.target.checked ? [...s.actions, a] : s.actions.filter((x) => x !== a) })
                            }
                          />
                          {a}
                        </label>
                      ))}
                    </td>
                    <td className="px-2 py-2">
                      <Input
                        value={s.condition ?? ""}
                        onChange={(e) => setStep(i, { condition: e.target.value })}
                        disabled={!editable}
                        placeholder="days > 10"
                        className="w-44 font-mono"
                      />
                    </td>
                    <td className="px-2 py-2">
                      <Input
                        type="number"
                        min={0}
                        max={365}
                        value={s.sla_days ?? ""}
                        onChange={(e) => setStep(i, { sla_days: e.target.value === "" ? null : Number(e.target.value) })}
                        disabled={!editable}
                        className="w-20"
                      />
                    </td>
                    <td className="px-2 py-2">
                      {editable && steps.length > 1 && (
                        <Button size="sm" variant="ghost" onClick={() => setSteps(steps.filter((_, j) => j !== i))} aria-label="remove">
                          <Trash2 size={14} />
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <Dialog open={approving} onClose={() => setApproving(false)} title={t("wfApproveDef")}>
        <div className="flex flex-col gap-4">
          <Alert>{t("wfMakerChecker")}</Alert>
          <Field label={t("wfApprovalNote")}>
            <Textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <Button onClick={() => approve.mutate()} disabled={note.trim().length < 5 || approve.isPending}>
            {t("approve")}
          </Button>
        </div>
      </Dialog>
    </div>
  );
}

function DefinitionPage() {
  const id = useSearchParams().get("id");
  const meta = useQuery<WfMeta>({ queryKey: ["workflow-meta"], queryFn: () => api("/workflow/meta") });
  const def = useQuery<WfDefinition>({
    queryKey: ["workflow-def", id],
    queryFn: () => api(`/workflow/definitions/${id}`),
    enabled: !!id,
  });
  if (!meta.data || (id && !def.data)) return <Spinner />;
  const d = id ? def.data! : null;
  return <Editor key={d ? `${d.id}:${d.version}` : "new"} def={d} meta={meta.data} />;
}

export default function Page() {
  return (
    <Suspense>
      <DefinitionPage />
    </Suspense>
  );
}
