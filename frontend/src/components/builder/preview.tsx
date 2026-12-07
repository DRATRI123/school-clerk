"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { Alert, Badge, cn, Input, Select, Textarea } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { pick, useI18n } from "@/lib/i18n";

import type { FieldDef, FormDef } from "./types";
import { NUMERIC } from "./types";

export type PreviewResult = {
  ok: boolean;
  values: Record<string, unknown>;
  errors: Record<string, { code: string; message: string }[]>;
  visible: Record<string, boolean>;
  trace: unknown[];
  analysis: {
    errors: { field: string; code: string; message: string }[];
    evaluation_order: string[];
    dependencies: Record<string, string[]>;
    mappings: { source: string; destination: string; mode: string; status: string }[];
  };
};

export function usePreview(def: FormDef, values: Record<string, unknown>, employeeId: string) {
  const payload = JSON.stringify({ def, values, employeeId });
  const [debounced, setDebounced] = useState(payload);
  useEffect(() => {
    const h = setTimeout(() => setDebounced(payload), 350);
    return () => clearTimeout(h);
  }, [payload]);
  return useQuery<PreviewResult, ApiError>({
    queryKey: ["form-preview", debounced],
    queryFn: () => {
      const p = JSON.parse(debounced);
      return api("/forms/preview", {
        method: "POST",
        body: { definition: p.def, values: p.values, employee_id: p.employeeId || undefined },
      });
    },
    enabled: def.fields.length > 0,
    placeholderData: (prev) => prev,
    retry: false,
  });
}

function display(v: unknown): string {
  if (v === null || v === undefined) return "";
  if (typeof v === "boolean") return v ? "✓" : "✗";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

function FieldInput({
  f,
  value,
  computed,
  onChange,
}: {
  f: FieldDef;
  value: unknown;
  computed: unknown;
  onChange: (v: unknown) => void;
}) {
  const { lang } = useI18n();
  const isComputed = !!f.formula || f.source_mode === "live" || f.readonly;
  if (isComputed)
    return (
      <div className="flex h-10 items-center rounded-lg border border-dashed border-border bg-surface-2 px-3 text-sm tabular">
        {display(computed)}
      </div>
    );
  const v = (value ?? computed ?? "") as string;
  switch (f.type) {
    case "long_text":
      return <Textarea rows={2} value={v} onChange={(e) => onChange(e.target.value)} />;
    case "date":
      return <Input type="date" value={v} onChange={(e) => onChange(e.target.value || null)} />;
    case "time":
      return <Input type="time" value={v} onChange={(e) => onChange(e.target.value || null)} />;
    case "yes_no":
    case "checkbox":
      return (
        <Select value={value === true ? "1" : value === false ? "0" : ""} onChange={(e) => onChange(e.target.value === "" ? null : e.target.value === "1")}>
          <option value="">—</option>
          <option value="1">{lang === "gu" ? "હા" : "Yes"}</option>
          <option value="0">{lang === "gu" ? "ના" : "No"}</option>
        </Select>
      );
    case "dropdown":
    case "radio":
      return (
        <Select value={v} onChange={(e) => onChange(e.target.value || null)}>
          <option value="">—</option>
          {(f.options ?? []).map((o) => (
            <option key={o.value} value={o.value}>
              {pick(o, "label", lang)}
            </option>
          ))}
        </Select>
      );
    case "repeating_table": {
      const rows = (Array.isArray(value) ? value : Array.isArray(computed) ? computed : []) as Record<string, unknown>[];
      const cols = f.columns ?? [];
      const set = (i: number, k: string, x: unknown) => onChange(rows.map((r, j) => (j === i ? { ...r, [k]: x } : r)));
      return (
        <div className="overflow-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-surface-2">
              <tr>
                {cols.map((c) => (
                  <th key={c.key} className="px-2 py-1 text-left font-medium">
                    {pick(c, "label", lang)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i} className="border-t border-border">
                  {cols.map((c) => (
                    <td key={c.key} className="p-1">
                      {c.formula ? (
                        <span className="px-2 tabular">{display(r[c.key])}</span>
                      ) : (
                        <Input
                          className="h-8"
                          type={NUMERIC.has(c.type) ? "number" : c.type === "date" ? "date" : "text"}
                          value={(r[c.key] as string) ?? ""}
                          onChange={(e) => set(i, c.key, e.target.value)}
                        />
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          <button type="button" className="w-full border-t border-border py-1 text-sm text-primary hover:bg-surface-2" onClick={() => onChange([...rows, {}])}>
            + {lang === "gu" ? "હરોળ ઉમેરો" : "Add row"}
          </button>
        </div>
      );
    }
    default:
      return (
        <Input
          type={NUMERIC.has(f.type) ? "number" : f.type === "email" ? "email" : "text"}
          step="any"
          value={v}
          onChange={(e) => onChange(e.target.value === "" ? null : e.target.value)}
        />
      );
  }
}

export function FormPreview({
  def,
  values,
  setValues,
  result,
  error,
}: {
  def: FormDef;
  values: Record<string, unknown>;
  setValues: (fn: (v: Record<string, unknown>) => Record<string, unknown>) => void;
  result?: PreviewResult;
  error?: ApiError | null;
}) {
  const { lang } = useI18n();
  return (
    <div data-testid="form-preview">
      {error && (
        <Alert tone="danger">
          {error.message}
          {Array.isArray((error.details as { errors?: unknown[] })?.errors) && (
            <ul className="mt-1 list-disc pl-5 text-xs">
              {((error.details as { errors: { loc: unknown[]; msg: string }[] }).errors ?? []).slice(0, 5).map((e, i) => (
                <li key={i}>
                  {e.loc?.join(".")}: {e.msg}
                </li>
              ))}
            </ul>
          )}
        </Alert>
      )}
      <div className="grid grid-cols-12 gap-3">
        {def.fields.map((f) => {
          if (result && result.visible?.[f.key] === false) return null;
          const errs = result?.errors?.[f.key] ?? [];
          return (
            <div key={f.key} style={{ gridColumn: `span ${f.width ?? 12} / span ${f.width ?? 12}` }} className="flex flex-col gap-1">
              <span className="flex items-center gap-1 text-sm font-medium">
                {pick(f, "label", lang)}
                {f.required && <span className="text-danger">*</span>}
                {f.formula && <Badge tone="info">ƒx</Badge>}
                {f.source && <Badge>{f.source_mode === "live" ? "live" : "auto"}</Badge>}
              </span>
              <FieldInput
                f={f}
                value={values[f.key]}
                computed={result?.values?.[f.key]}
                onChange={(v) => setValues((s) => ({ ...s, [f.key]: v }))}
              />
              {errs.map((e, i) => (
                <span key={i} className={cn("text-xs text-danger")}>
                  {e.message}
                </span>
              ))}
            </div>
          );
        })}
      </div>
    </div>
  );
}
