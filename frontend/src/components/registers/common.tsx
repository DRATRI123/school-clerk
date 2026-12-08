"use client";

// Small shared pieces for the register tabs (stock, library, grants, inspections).

import { useMutation } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Button, Dialog, Field, Input, Select, Textarea } from "@/components/ui";
import { download } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

export type FieldSpec = {
  key: string;
  label: string;
  type?: "text" | "date" | "number" | "select" | "textarea";
  options?: { value: string; label: string }[];
  required?: boolean;
  wide?: boolean;
  step?: string;
  hint?: string;
};

export const today = () => new Date().toISOString().slice(0, 10);

/** Indian grouping for Decimal strings from the API (display only; values stay strings). */
export function fmtAmount(v?: string | number | null): string {
  if (v === null || v === undefined || v === "") return "";
  const s = String(v);
  const neg = s.startsWith("-");
  const [int, frac] = (neg ? s.slice(1) : s).split(".");
  const last3 = int.slice(-3);
  const rest = int.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",");
  return `${neg ? "-" : ""}${rest ? `${rest},` : ""}${last3}${frac !== undefined ? `.${frac}` : ""}`;
}

export function FormDialog({
  title,
  fields,
  initial,
  onClose,
  onSubmit,
  children,
}: {
  title: string;
  fields: FieldSpec[];
  initial?: Record<string, string>;
  onClose: () => void;
  onSubmit: (values: Record<string, string | null>) => Promise<unknown>;
  children?: React.ReactNode;
}) {
  const { t } = useI18n();
  const [v, setV] = useState<Record<string, string>>(() =>
    Object.fromEntries(fields.map((f) => [f.key, initial?.[f.key] ?? (f.type === "date" && f.required ? today() : "")])),
  );
  const save = useMutation({
    mutationFn: () => onSubmit(Object.fromEntries(Object.entries(v).map(([k, x]) => [k, x.trim() === "" ? null : x]))),
    onSuccess: () => onClose(),
  });
  const set = (k: string) => (e: { target: { value: string } }) => setV((x) => ({ ...x, [k]: e.target.value }));
  return (
    <Dialog open onClose={onClose} title={title}>
      <form
        className="grid gap-4 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        {save.isError && (
          <div className="sm:col-span-2">
            <Alert tone="danger">{errorText(save.error)}</Alert>
          </div>
        )}
        {children && <div className="sm:col-span-2">{children}</div>}
        {fields.map((f) => (
          <Field key={f.key} label={f.label} hint={f.hint} className={f.wide || f.type === "textarea" ? "sm:col-span-2" : ""}>
            {f.type === "select" ? (
              <Select value={v[f.key]} onChange={set(f.key)} required={f.required}>
                {f.options!.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </Select>
            ) : f.type === "textarea" ? (
              <Textarea rows={3} value={v[f.key]} onChange={set(f.key)} required={f.required} />
            ) : (
              <Input
                type={f.type ?? "text"}
                step={f.step}
                inputMode={f.type === "number" ? "decimal" : undefined}
                value={v[f.key]}
                onChange={set(f.key)}
                required={f.required}
              />
            )}
          </Field>
        ))}
        <div className="sm:col-span-2">
          <Button type="submit" disabled={save.isPending}>
            {save.isPending ? t("saving") : t("save")}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export function ExportButton({ path, query, filename }: { path: string; query: Record<string, string>; filename: string }) {
  const { lang } = useI18n();
  const toast = useToast();
  const exp = useMutation({
    mutationFn: () => download(`${path}?${new URLSearchParams({ ...query, lang })}`, undefined, filename),
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <Button variant="secondary" onClick={() => exp.mutate()} disabled={exp.isPending}>
      <Download size={16} /> Excel
    </Button>
  );
}

export function Th({ children, right }: { children?: React.ReactNode; right?: boolean }) {
  return <th className={`px-3 py-2.5 ${right ? "text-right" : ""}`}>{children}</th>;
}

export function Td({ children, right, className }: { children?: React.ReactNode; right?: boolean; className?: string }) {
  return <td className={`px-3 py-2 ${right ? "text-right tabular" : ""} ${className ?? ""}`}>{children}</td>;
}

export const THEAD = "bg-surface-2 text-left text-xs uppercase tracking-wide text-muted";
