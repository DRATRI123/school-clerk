"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, Download, Lock, Pencil, RefreshCw, Trash2, Undo2 } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, CardHeader, Dialog, Field, Input, PageHeader, Spinner, Textarea } from "@/components/ui";
import { api, download } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { pick, useI18n } from "@/lib/i18n";
import { headLabel, type HeadMeta, type Line, money, monthName, RUN_TONE, type Run } from "@/lib/salary";
import { useSession } from "@/lib/session";

function InputsDialog({ run, line, onClose }: { run: Run; line: Line; onClose: () => void }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const manual = (run.heads ?? []).filter((h) => h.manual);
  const [vals, setVals] = useState<Record<string, string>>({ ...line.inputs });
  const [remarks, setRemarks] = useState(line.remarks ?? "");
  const save = useMutation({
    mutationFn: () => api(`/salary/lines/${line.id}`, { method: "PATCH", body: { inputs: vals, remarks: remarks || null, expected_version: line.version } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["salary-run", run.id] });
      onClose();
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  const fields = [
    ...(run.inputs_meta ?? []).map((i) => ({ key: i.key, label: pick(i, "label", lang), hint: String(line.computed.values?.[i.key] ?? "") })),
    ...manual.map((h) => ({ key: h.key, label: headLabel(h, lang), hint: line.computed.heads[h.key] ?? "" })),
  ];
  return (
    <Dialog open onClose={onClose} title={`${t("monthlyInputs")} — ${(lang === "gu" ? line.name_gu : line.name_en) || line.name_en}`}>
      <div className="flex flex-col gap-3">
        {fields.map((f) => (
          <Field key={f.key} label={f.label}>
            <Input
              inputMode="decimal"
              value={vals[f.key] ?? ""}
              placeholder={f.hint}
              onChange={(e) => setVals((v) => ({ ...v, [f.key]: e.target.value }))}
              data-testid={`input-${f.key}`}
            />
          </Field>
        ))}
        <Field label={t("remarks")}>
          <Textarea rows={2} value={remarks} onChange={(e) => setRemarks(e.target.value)} />
        </Field>
        <Button onClick={() => save.mutate()} disabled={save.isPending} data-testid="save-inputs">
          {t("save")}
        </Button>
      </div>
    </Dialog>
  );
}

function OverrideDialog({ run, line, head, onClose }: { run: Run; line: Line; head: HeadMeta; onClose: () => void }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const current = line.overrides[head.key];
  const [value, setValue] = useState(current?.value ?? line.computed.heads[head.key] ?? "");
  const [reason, setReason] = useState(current?.reason ?? "");
  const send = useMutation({
    mutationFn: (v: string | null) => api(`/salary/lines/${line.id}/override`, { method: "POST", body: { head: head.key, value: v, reason } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["salary-run", run.id] });
      onClose();
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <Dialog open onClose={onClose} title={`${t("override")} — ${headLabel(head, lang)}`}>
      <div className="flex flex-col gap-3">
        <Field label={t("result")}>
          <Input inputMode="decimal" value={value} onChange={(e) => setValue(e.target.value)} />
        </Field>
        <Field label={t("reason")}>
          <Textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} />
        </Field>
        <div className="flex gap-2">
          <Button onClick={() => send.mutate(value)} disabled={reason.trim().length < 5 || value === "" || send.isPending}>
            {t("override")}
          </Button>
          {current && (
            <Button variant="ghost" onClick={() => send.mutate(null)}>
              {t("removeOverride")}
            </Button>
          )}
        </div>
      </div>
    </Dialog>
  );
}

function RunSheet() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const router = useRouter();
  const { can } = useSession();
  const id = useSearchParams().get("id");
  const q = useQuery<Run>({ queryKey: ["salary-run", id], queryFn: () => api(`/salary/runs/${id}`), enabled: !!id });
  const [editing, setEditing] = useState<Line | null>(null);
  const [overriding, setOverriding] = useState<{ line: Line; head: HeadMeta } | null>(null);
  const [dialog, setDialog] = useState<"" | "check" | "return">("");
  const [note, setNote] = useState("");
  const onErr = (e: unknown) => toast(errorText(e), "danger");
  const action = useMutation({
    mutationFn: (a: "check" | "return" | "lock" | "recompute") =>
      api(`/salary/runs/${id}/${a}`, { method: "POST", body: a === "check" ? { note: note || null } : a === "return" ? { reason: note } : undefined }),
    onSuccess: (r: Run) => {
      qc.setQueryData(["salary-run", id], r);
      qc.invalidateQueries({ queryKey: ["salary-runs"] });
      setDialog("");
      setNote("");
    },
    onError: onErr,
  });
  const del = useMutation({
    mutationFn: () => api(`/salary/runs/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["salary-runs"] });
      router.push("/salary/");
    },
    onError: onErr,
  });
  if (q.error) return <Alert tone="danger">{errorText(q.error)}</Alert>;
  const run = q.data;
  if (!run) return <Spinner />;
  const heads = run.heads ?? [];
  const earn = heads.filter((h) => h.kind === "earning");
  const ded = heads.filter((h) => h.kind === "deduction");
  const emp = heads.filter((h) => h.kind === "employer");
  const draft = run.status === "draft";
  const editable = draft && can("salary.write");
  const cols: (HeadMeta | "gross" | "ded" | "net")[] = [...earn, "gross", ...ded, "ded", "net", ...emp];
  const total = (k: string) => (k === "gross" ? run.totals.gross : k === "ded" ? run.totals.total_deductions : k === "net" ? run.totals.net : run.totals.heads?.[k]);
  const cell = (ln: Line, c: (typeof cols)[number]) => {
    if (c === "gross") return <span className="font-medium">{money(ln.computed.totals.gross)}</span>;
    if (c === "ded") return <span className="font-medium">{money(ln.computed.totals.total_deductions)}</span>;
    if (c === "net") return <span className="font-semibold">{money(ln.computed.totals.net)}</span>;
    const o = ln.overrides[c.key];
    const v = money(ln.computed.heads[c.key]);
    if (editable && c.overridable)
      return (
        <button className={o ? "text-primary underline decoration-dotted" : "hover:underline"} title={o?.reason} onClick={() => setOverriding({ line: ln, head: c })}>
          {v || "0"}
          {o ? "*" : ""}
        </button>
      );
    return (
      <span title={o?.reason} className={o ? "text-primary" : undefined}>
        {v}
        {o ? "*" : ""}
      </span>
    );
  };
  return (
    <>
      <PageHeader
        title={`${run.kind === "arrear" ? t("arrearRun") : t("salary")} — ${monthName(run.month, lang)} ${run.year}`}
        sub={[
          run.school ? pick(run.school, "name", lang) : t("allSchools"),
          `${t("cityClass")} ${run.city_class}`,
          run.pack ? `${pick(run.pack, "name", lang)} v${run.pack.version}` : "",
          run.kind === "arrear" && run.period_from ? `${fmtDate(run.period_from)} – ${fmtDate(run.period_to)}` : "",
          run.title ?? "",
        ]
          .filter(Boolean)
          .join(" · ")}
        actions={
          <>
            <Badge tone={RUN_TONE[run.status]}>{t(run.status)}</Badge>
            {editable && (
              <Button variant="secondary" onClick={() => action.mutate("recompute")} disabled={action.isPending}>
                <RefreshCw size={16} /> {t("recompute")}
              </Button>
            )}
            {draft && can("salary.check") && (
              <Button onClick={() => setDialog("check")} data-testid="check-run">
                <BadgeCheck size={16} /> {t("checkRun")}
              </Button>
            )}
            {run.status === "checked" && can("salary.check") && (
              <>
                <Button onClick={() => action.mutate("lock")} data-testid="lock-run">
                  <Lock size={16} /> {t("lockRun")}
                </Button>
                <Button variant="ghost" onClick={() => setDialog("return")}>
                  <Undo2 size={16} /> {t("returnRun")}
                </Button>
              </>
            )}
            <Button variant="secondary" onClick={() => download(`/salary/runs/${id}/export.xlsx?lang=${lang}`, undefined, `salary-${run.year}-${run.month}.xlsx`).catch(onErr)}>
              <Download size={16} /> {t("exportExcel")}
            </Button>
            {run.status === "locked" && (
              <>
                <Button
                  variant="secondary"
                  title={t("bankAdviceHint")}
                  onClick={() => download(`/salary/runs/${id}/bank-advice?format=xlsx&lang=${lang}`, undefined, `bank-advice-${run.year}-${run.month}.xlsx`).catch(onErr)}
                  data-testid="bank-advice-xlsx"
                >
                  <Download size={16} /> {t("bankAdvice")} (Excel)
                </Button>
                <Button
                  variant="ghost"
                  title={t("bankAdviceHint")}
                  onClick={() => download(`/salary/runs/${id}/bank-advice?format=csv&lang=${lang}`, undefined, `bank-advice-${run.year}-${run.month}.csv`).catch(onErr)}
                >
                  CSV
                </Button>
              </>
            )}
            {editable && (
              <Button variant="ghost" onClick={() => confirm(t("delete") + "?") && del.mutate()} aria-label={t("delete")}>
                <Trash2 size={16} />
              </Button>
            )}
          </>
        }
      />
      <div className="mb-4 flex flex-col gap-3">
        <Alert tone="warning">{lang === "gu" ? run.notice_gu : run.notice_en}</Alert>
        {run.status === "locked" && <Alert>{t("lockedNotice")}</Alert>}
        {!!run.totals.lines_with_errors && (
          <Alert tone="danger">
            {t("lineErrors")}: {run.totals.lines_with_errors}
          </Alert>
        )}
      </div>
      <div className="mb-4 grid gap-3 sm:grid-cols-4">
        {[
          [t("employeesCount"), String(run.totals.employees ?? 0)],
          [t("gross"), money(run.totals.gross)],
          [t("totalDeductions"), money(run.totals.total_deductions)],
          [t("netPay"), money(run.totals.net)],
        ].map(([k, v]) => (
          <Card key={k} className="p-4">
            <div className="text-xs text-muted">{k}</div>
            <div className="text-xl font-semibold tabular" data-testid={`total-${k}`}>
              {v}
            </div>
          </Card>
        ))}
      </div>
      <Card className="overflow-auto">
        <CardHeader title={t("salaryRuns")} />
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              <th className="sticky left-0 bg-surface px-4 py-2 text-left">{t("employee")}</th>
              {cols.map((c) => (
                <th key={typeof c === "string" ? c : c.key} className="whitespace-nowrap px-2 text-right" title={typeof c === "string" ? undefined : `${c.rounding}`}>
                  {c === "gross" ? t("gross") : c === "ded" ? t("totalDeductions") : c === "net" ? t("netPay") : headLabel(c, lang, true)}
                </th>
              ))}
              <th className="px-4" />
            </tr>
          </thead>
          <tbody>
            {(run.lines ?? []).map((ln) => (
              <tr key={ln.id} className="border-t border-border" data-testid="salary-line">
                <td className="sticky left-0 bg-surface px-4 py-2">
                  <Link href={`/salary/slip/?id=${ln.id}`} className="font-medium hover:underline">
                    {(lang === "gu" ? ln.name_gu || ln.name_en : ln.name_en || ln.name_gu) ?? "—"}
                  </Link>
                  <div className="text-xs text-muted">
                    {[ln.employee_code, ln.designation, ln.computed.master?.employee?.pay_level && `L${ln.computed.master.employee.pay_level}`].filter(Boolean).join(" · ")}
                  </div>
                  {!ln.computed.ok && (
                    <div className="text-xs text-danger">
                      {Object.entries(ln.computed.errors ?? {})
                        .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.map((x: { message?: string }) => x.message ?? JSON.stringify(x)).join(", ") : JSON.stringify(v)}`)
                        .join("; ")}
                    </div>
                  )}
                </td>
                {cols.map((c) => (
                  <td key={typeof c === "string" ? c : c.key} className="whitespace-nowrap px-2 text-right tabular">
                    {cell(ln, c)}
                  </td>
                ))}
                <td className="px-4 text-right">
                  {editable && (
                    <Button size="sm" variant="ghost" onClick={() => setEditing(ln)} aria-label={t("monthlyInputs")} data-testid="edit-inputs">
                      <Pencil size={14} />
                    </Button>
                  )}
                </td>
              </tr>
            ))}
            <tr className="border-t-2 border-border font-semibold">
              <td className="sticky left-0 bg-surface px-4 py-2">{t("total")}</td>
              {cols.map((c) => (
                <td key={typeof c === "string" ? c : c.key} className="whitespace-nowrap px-2 text-right tabular">
                  {money(total(typeof c === "string" ? c : c.key))}
                </td>
              ))}
              <td />
            </tr>
          </tbody>
        </table>
      </Card>
      {editing && <InputsDialog run={run} line={editing} onClose={() => setEditing(null)} />}
      {overriding && <OverrideDialog run={run} line={overriding.line} head={overriding.head} onClose={() => setOverriding(null)} />}
      <Dialog open={!!dialog} onClose={() => setDialog("")} title={dialog === "check" ? t("checkRun") : t("returnRun")}>
        <div className="flex flex-col gap-3">
          <Field label={dialog === "check" ? t("remarks") : t("reason")}>
            <Textarea rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <Button
            onClick={() => action.mutate(dialog as "check" | "return")}
            disabled={action.isPending || (dialog === "return" && note.trim().length < 5)}
            data-testid="confirm-run-action"
          >
            {dialog === "check" ? t("checkRun") : t("returnRun")}
          </Button>
        </div>
      </Dialog>
    </>
  );
}

export default function RunPage() {
  return (
    <Suspense fallback={<Spinner />}>
      <RunSheet />
    </Suspense>
  );
}
