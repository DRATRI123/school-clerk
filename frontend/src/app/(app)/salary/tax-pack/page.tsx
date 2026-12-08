"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Archive, BadgeCheck, CopyPlus, Save } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, CardHeader, Dialog, Field, PageHeader, Spinner, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { pick, useI18n } from "@/lib/i18n";
import { money, type TaxDeduction, type TaxPack } from "@/lib/salary";
import { useSession } from "@/lib/session";

type Slab = { upto: string | number | null; rate: string | number };
type RegimeDef = {
  label_en: string;
  label_gu?: string;
  reference?: string;
  slabs: Slab[];
  standard_deduction?: string | number;
  deductions?: string[];
  rebate?: { income_limit: string | number; max_rebate: string | number; marginal_relief?: boolean } | null;
};

function TaxPackView() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const router = useRouter();
  const { can } = useSession();
  const id = useSearchParams().get("id");
  const q = useQuery<TaxPack>({ queryKey: ["tax-pack", id], queryFn: () => api(`/salary/tax/packs/${id}`), enabled: !!id });
  const pack = q.data;
  const [json, setJson] = useState("");
  const [loadedFor, setLoadedFor] = useState<unknown>(null);
  if (pack?.definition && pack !== loadedFor) {
    setLoadedFor(pack);
    setJson(JSON.stringify(pack.definition, null, 2));
  }
  const [approveOpen, setApproveOpen] = useState(false);
  const [note, setNote] = useState("");
  const onErr = (e: unknown) => toast(errorText(e), "danger");
  const refresh = (p: TaxPack) => {
    qc.setQueryData(["tax-pack", id], p);
    qc.invalidateQueries({ queryKey: ["tax-packs"] });
  };
  const save = useMutation({
    mutationFn: () => {
      let definition: unknown;
      try {
        definition = JSON.parse(json);
      } catch {
        throw new Error("JSON");
      }
      return api(`/salary/tax/packs/${id}`, { method: "PATCH", body: { definition, expected_version: pack?.version } });
    },
    onSuccess: (p) => (refresh(p), toast(t("saved"))),
    onError: onErr,
  });
  const approve = useMutation({
    mutationFn: () => api(`/salary/tax/packs/${id}/approve`, { method: "POST", body: { note } }),
    onSuccess: (p) => (refresh(p), setApproveOpen(false)),
    onError: onErr,
  });
  const newVersion = useMutation({
    mutationFn: () => api(`/salary/tax/packs/${id}/new-version`, { method: "POST" }),
    onSuccess: (p) => router.push(`/salary/tax-pack/?id=${p.id}`),
    onError: onErr,
  });
  const retire = useMutation({ mutationFn: () => api(`/salary/tax/packs/${id}/retire`, { method: "POST" }), onSuccess: refresh, onError: onErr });

  if (q.error) return <Alert tone="danger">{errorText(q.error)}</Alert>;
  if (!pack?.definition) return <Spinner />;
  const def = pack.definition as { description_en?: string; description_gu?: string; regimes: Record<string, RegimeDef>; deductions: TaxDeduction[]; cess_percent?: string | number };
  const isDraft = pack.status === "draft";
  const manage = can("salary.tax.manage");
  const dirty = json !== JSON.stringify(pack.definition, null, 2);
  return (
    <>
      <PageHeader
        title={pick(pack, "name", lang)}
        sub={`${pack.key} · ${t("financialYearShort")} ${pack.fy_label} · ${t("version")} ${pack.pack_version}`}
        actions={
          <>
            <Badge tone={pack.status === "approved" ? "success" : isDraft ? "warning" : "neutral"}>
              {pack.status === "approved" ? t("approved") : isDraft ? t("draft") : pack.status}
            </Badge>
            {isDraft && manage && (
              <>
                <Button onClick={() => save.mutate()} disabled={!dirty || save.isPending}>
                  <Save size={16} /> {t("save")}
                </Button>
                <Button variant="secondary" onClick={() => setApproveOpen(true)} disabled={dirty} data-testid="approve-tax-pack">
                  <BadgeCheck size={16} /> {t("approvePack")}
                </Button>
              </>
            )}
            {!isDraft && manage && (
              <Button variant="secondary" onClick={() => newVersion.mutate()}>
                <CopyPlus size={16} /> {t("newVersion")}
              </Button>
            )}
            {pack.status === "approved" && manage && (
              <Button variant="ghost" onClick={() => retire.mutate()}>
                <Archive size={16} /> {t("retire")}
              </Button>
            )}
          </>
        }
      />
      <div className="mb-4 flex flex-col gap-3">
        {isDraft && <Alert tone="warning">{t("draftPackWarning")}</Alert>}
        {(lang === "gu" ? def.description_gu : def.description_en) && <Alert>{lang === "gu" ? def.description_gu : def.description_en}</Alert>}
        {!!pack.errors?.length && (
          <Alert tone="danger">
            {pack.errors.map((e, i) => (
              <div key={i}>
                {(e.loc ?? []).join(".")}: {e.msg}
              </div>
            ))}
          </Alert>
        )}
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        {(["old", "new"] as const).map((k) => {
          const r = def.regimes?.[k];
          if (!r) return null;
          return (
            <Card key={k}>
              <CardHeader title={pick(r, "label", lang)} sub={r.reference} />
              <table className="w-full text-sm">
                <tbody>
                  {r.slabs.map((s, i) => (
                    <tr key={i} className="border-t border-border">
                      <td className="px-5 py-1.5">{s.upto === null ? "…" : `≤ ₹ ${money(String(s.upto))}`}</td>
                      <td className="px-5 text-right tabular">{String(s.rate)}%</td>
                    </tr>
                  ))}
                  <tr className="border-t border-border">
                    <td className="px-5 py-1.5 text-muted">16(ia)</td>
                    <td className="px-5 text-right tabular">₹ {money(String(r.standard_deduction ?? 0))}</td>
                  </tr>
                  {r.rebate && (
                    <tr className="border-t border-border">
                      <td className="px-5 py-1.5 text-muted">87A</td>
                      <td className="px-5 text-right tabular">
                        ≤ ₹ {money(String(r.rebate.income_limit))} → ₹ {money(String(r.rebate.max_rebate))}
                        {r.rebate.marginal_relief ? " (MR)" : ""}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </Card>
          );
        })}
        <Card className="lg:col-span-2">
          <CardHeader title={t("deductions")} sub={`Cess ${String(def.cess_percent ?? "")}%`} />
          <table className="w-full text-sm">
            <tbody>
              {(def.deductions ?? []).map((d) => (
                <tr key={d.key} className="border-t border-border">
                  <td className="px-5 py-1.5">
                    <span className="font-medium">{d.section}</span> {pick(d, "label", lang)}
                  </td>
                  <td className="px-5 text-right tabular">{d.cap === null || d.cap === undefined ? "—" : `₹ ${money(String(d.cap))}`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
        <Card className="lg:col-span-2">
          <CardHeader title={t("advancedJson")} />
          <div className="p-4">
            <Textarea rows={24} className="font-mono text-xs" value={json} disabled={!isDraft || !manage} onChange={(e) => setJson(e.target.value)} aria-label="JSON" />
          </div>
        </Card>
      </div>
      <Dialog open={approveOpen} onClose={() => setApproveOpen(false)} title={t("approvePack")}>
        <div className="flex flex-col gap-3">
          <Alert tone="warning">{t("draftPackWarning")}</Alert>
          <Field label={t("remarks")}>
            <Textarea rows={3} value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <Button onClick={() => approve.mutate()} disabled={note.trim().length < 5 || approve.isPending}>
            <BadgeCheck size={16} /> {t("approve")}
          </Button>
        </div>
      </Dialog>
    </>
  );
}

export default function TaxPackPage() {
  return (
    <Suspense fallback={<Spinner />}>
      <TaxPackView />
    </Suspense>
  );
}
