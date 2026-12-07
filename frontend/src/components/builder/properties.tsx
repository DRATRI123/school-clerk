"use client";

import { useQuery } from "@tanstack/react-query";

import { FormulaEditor } from "@/components/formula/formula-editor";
import { Field, Input, Select, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

import { type FieldDef, FIELD_TYPES, HAS_OPTIONS, NUMERIC } from "./types";

type CatalogItem = { key: string; type: string; label_en: string; label_gu: string | null; sensitive: boolean };

export function useCatalog() {
  return useQuery<CatalogItem[]>({ queryKey: ["mapping-catalog"], queryFn: () => api("/mapping/catalog"), staleTime: 300_000 });
}

const optsToText = (o: FieldDef["options"]) => (o ?? []).map((x) => [x.value, x.label_en, x.label_gu ?? ""].join("|")).join("\n");
const textToOpts = (s: string) =>
  s
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean)
    .map((l) => {
      const [value, en, gu] = l.split("|").map((x) => x.trim());
      return { value, label_en: en || value, label_gu: gu || null };
    });
const colsToText = (c: FieldDef["columns"]) =>
  (c ?? []).map((x) => [x.key, x.type, x.label_en, x.label_gu ?? "", x.formula ?? ""].join("|")).join("\n");
const textToCols = (s: string): FieldDef[] =>
  s
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean)
    .map((l) => {
      const [key, type, en, gu, formula] = l.split("|").map((x) => x.trim());
      const c: FieldDef = { key, type: type || "text", label_en: en || key, label_gu: gu || null };
      if (formula) {
        c.formula = formula;
        c.readonly = true;
      }
      return c;
    });

export function PropertiesPanel({
  field,
  allKeys,
  onChange,
}: {
  field: FieldDef;
  allKeys: string[];
  onChange: (patch: Partial<FieldDef>) => void;
}) {
  const { t, lang } = useI18n();
  const catalog = useCatalog();
  const known = [...allKeys, ...(catalog.data ?? []).map((c) => c.key)];

  return (
    <div className="flex flex-col gap-4" data-testid="properties">
      <Field label={t("fieldKey")} hint="lower_snake_case">
        <Input
          value={field.key}
          className="font-mono"
          onChange={(e) => onChange({ key: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_") })}
        />
      </Field>
      <Field label="Type">
        <Select value={field.type} onChange={(e) => onChange({ type: e.target.value })}>
          {FIELD_TYPES.map((ft) => (
            <option key={ft.type} value={ft.type}>
              {lang === "gu" ? ft.gu : ft.en}
            </option>
          ))}
        </Select>
      </Field>
      <Field label={t("labelGu")}>
        <Input value={field.label_gu ?? ""} onChange={(e) => onChange({ label_gu: e.target.value || null })} />
      </Field>
      <Field label={t("labelEn")}>
        <Input value={field.label_en} onChange={(e) => onChange({ label_en: e.target.value })} />
      </Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label={t("width")}>
          <Select value={field.width ?? 12} onChange={(e) => onChange({ width: Number(e.target.value) })}>
            {[3, 4, 6, 8, 12].map((w) => (
              <option key={w} value={w}>
                {w}
              </option>
            ))}
          </Select>
        </Field>
        {NUMERIC.has(field.type) || field.type === "formula" ? (
          <Field label="Decimals">
            <Input
              type="number"
              min={0}
              max={6}
              value={field.precision ?? ""}
              onChange={(e) => onChange({ precision: e.target.value === "" ? null : Number(e.target.value) })}
            />
          </Field>
        ) : (
          <div />
        )}
      </div>
      <div className="flex gap-4 text-sm">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={!!field.required} onChange={(e) => onChange({ required: e.target.checked })} />
          {t("required")}
        </label>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={!!field.readonly} onChange={(e) => onChange({ readonly: e.target.checked })} />
          {t("readonly")}
        </label>
      </div>

      {(field.type === "formula" || field.formula != null) && (
        <Field label={t("expression")}>
          <FormulaEditor
            value={field.formula ?? ""}
            onChange={(v) => onChange({ formula: v || (field.type === "formula" ? "" : null) })}
            knownFields={known.filter((k) => k !== field.key)}
          />
        </Field>
      )}

      {field.type !== "formula" && field.type !== "repeating_table" && (
        <div className="grid grid-cols-[1fr_auto] gap-2">
          <Field label={t("source")}>
            <Select value={field.source ?? ""} onChange={(e) => onChange({ source: e.target.value || null })}>
              <option value="">—</option>
              {(catalog.data ?? []).map((c) => (
                <option key={c.key} value={c.key}>
                  {(lang === "gu" ? c.label_gu || c.label_en : c.label_en) + ` (${c.key})`}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t("sourceMode")}>
            <Select
              value={field.source_mode ?? "prefill"}
              disabled={!field.source}
              onChange={(e) => onChange({ source_mode: e.target.value as "prefill" | "live" })}
            >
              <option value="prefill">prefill</option>
              <option value="live">live</option>
            </Select>
          </Field>
        </div>
      )}

      {HAS_OPTIONS.has(field.type) && (
        <Field label={t("options")}>
          <Textarea
            rows={4}
            className="font-mono"
            defaultValue={optsToText(field.options)}
            key={field.key + field.type}
            onBlur={(e) => onChange({ options: textToOpts(e.target.value) })}
          />
        </Field>
      )}

      {field.type === "repeating_table" && (
        <Field label={t("columns")} hint="key|type|English|ગુજરાતી|formula (optional)">
          <Textarea
            rows={4}
            className="font-mono"
            defaultValue={colsToText(field.columns)}
            key={field.key}
            onBlur={(e) => onChange({ columns: textToCols(e.target.value) })}
          />
        </Field>
      )}

      <Field label={t("visibleIf")}>
        <FormulaEditor
          value={field.visible_if ?? ""}
          onChange={(v) => onChange({ visible_if: v || null })}
          knownFields={known.filter((k) => k !== field.key)}
          rows={2}
        />
      </Field>
    </div>
  );
}
