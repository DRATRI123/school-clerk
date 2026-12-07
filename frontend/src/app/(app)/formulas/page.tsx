"use client";

import { useMutation } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { FormulaEditor, FunctionPalette } from "@/components/formula/formula-editor";
import { Alert, Button, Card, CardHeader, Field, Input, PageHeader } from "@/components/ui";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

const SAMPLE = 'IF(YEARS_BETWEEN(appointment_date, TODAY()) >= 10, "Eligible for review", "Not yet eligible")';

type Row = { key: string; value: string };

function parseValue(v: string): unknown {
  const s = v.trim();
  if (s === "") return null;
  if (/^-?\d+(\.\d+)?$/.test(s)) return s; // keep numbers as text: exact Decimal on the server
  if (/^(true|false)$/i.test(s)) return s.toLowerCase() === "true";
  if (s.startsWith("[")) {
    try {
      return JSON.parse(s);
    } catch {
      return s;
    }
  }
  return s;
}

export default function FormulasPage() {
  const { t } = useI18n();
  const [expr, setExpr] = useState(SAMPLE);
  const [asOf, setAsOf] = useState("");
  const [rows, setRows] = useState<Row[]>([
    { key: "appointment_date", value: "2012-06-15" },
    { key: "basic_pay", value: "45000" },
    { key: "da_rate", value: "58" },
  ]);

  const run = useMutation({
    mutationFn: () =>
      api("/formulas/evaluate", {
        method: "POST",
        body: {
          expression: expr,
          as_of: asOf || undefined,
          values: Object.fromEntries(rows.filter((r) => r.key.trim()).map((r) => [r.key.trim(), parseValue(r.value)])),
        },
      }),
  });
  useEffect(() => {
    const h = setTimeout(() => expr.trim() && run.mutate(), 400);
    return () => clearTimeout(h);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [expr, rows, asOf]);

  return (
    <>
      <PageHeader title={t("formulas")} sub="IF · SUM · ROUND · PERCENT · YEARS_BETWEEN · SERVICE_PERIOD · RETIREMENT_DATE · LOOKUP …" />
      <div className="grid gap-6 lg:grid-cols-[1fr_320px]">
        <div className="flex flex-col gap-6">
          <Card className="p-5">
            <Field label={t("expression")}>
              <FormulaEditor value={expr} onChange={setExpr} rows={4} />
            </Field>
            <div className="mt-2 rounded-lg bg-surface-2 p-4">
              <div className="text-xs text-muted">{t("result")}</div>
              {run.data?.ok ? (
                <div className="mt-1 text-2xl font-semibold tabular" data-testid="formula-result">
                  {String(run.data.result)}
                </div>
              ) : run.data ? (
                <div className="mt-1 text-danger">{run.data.error.message}</div>
              ) : (
                <div className="mt-1 text-muted">—</div>
              )}
            </div>
            <p className="mt-3 text-xs text-muted">{t("previewNotice")}</p>
          </Card>
          <Card>
            <CardHeader
              title={t("testValues")}
              actions={
                <Button size="sm" variant="secondary" onClick={() => setRows((r) => [...r, { key: "", value: "" }])}>
                  <Plus size={14} /> {t("add")}
                </Button>
              }
            />
            <div className="flex flex-col gap-2 p-5">
              <Field label={t("asOf")} className="max-w-xs">
                <Input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
              </Field>
              {rows.map((r, i) => (
                <div key={i} className="flex gap-2">
                  <Input
                    value={r.key}
                    placeholder="field_key"
                    className="font-mono"
                    onChange={(e) => setRows((rs) => rs.map((x, j) => (j === i ? { ...x, key: e.target.value } : x)))}
                  />
                  <Input
                    value={r.value}
                    placeholder='45000 · 2012-06-15 · text · [{"amount": 100}]'
                    onChange={(e) => setRows((rs) => rs.map((x, j) => (j === i ? { ...x, value: e.target.value } : x)))}
                  />
                  <Button variant="ghost" aria-label={t("delete")} onClick={() => setRows((rs) => rs.filter((_, j) => j !== i))}>
                    <Trash2 size={16} />
                  </Button>
                </div>
              ))}
              <Alert>
                Tip: dates as 2026-04-01 or 01/04/2026; repeating tables as JSON, e.g. <code>[{`{"amount": 3000}`}]</code> →{" "}
                <code>SUM(deductions.amount)</code>
              </Alert>
            </div>
          </Card>
        </div>
        <Card className="h-[calc(100vh-10rem)] p-4 lg:sticky lg:top-20">
          <div className="mb-2 font-semibold">{t("functions")}</div>
          <FunctionPalette onInsert={(s) => setExpr((e) => (e ? `${e} ${s}` : s))} />
        </Card>
      </div>
    </>
  );
}
