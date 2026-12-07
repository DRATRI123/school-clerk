"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { cn } from "@/components/ui";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

// Lightweight highlighter mirroring the backend lexer's token classes.
const TOKEN = /("(?:[^"\\]|\\.)*"?|'(?:[^'\\]|\\.)*'?)|(\{[^}]*\}?)|(\d+(?:\.\d+)?)|([A-Za-z_઀-૿][\w.઀-૿]*)(\s*\()?|(\s+)|(.)/g;
const KEYWORDS = new Set(["AND", "OR", "NOT", "TRUE", "FALSE", "NULL"]);

function highlight(src: string): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  let m: RegExpExecArray | null;
  let i = 0;
  TOKEN.lastIndex = 0;
  while ((m = TOKEN.exec(src))) {
    const [all, str, brace, num, ident, paren, ws] = m;
    let cls = "";
    if (str) cls = "text-success";
    else if (brace) cls = "text-primary";
    else if (num) cls = "text-warning";
    else if (ident && paren) cls = "font-semibold text-primary";
    else if (ident && KEYWORDS.has(ident.toUpperCase())) cls = "font-semibold text-danger";
    else if (ident) cls = "text-foreground underline decoration-dotted decoration-muted";
    else if (!ws) cls = "text-muted";
    if (ident && paren) {
      out.push(<span key={i++} className={cls}>{ident}</span>, <span key={i++} className="text-muted">{paren}</span>);
    } else out.push(<span key={i++} className={cls}>{all}</span>);
  }
  return out;
}

export type ValidateResult = { valid: boolean; errors: { code: string; message: string; position: number | null }[]; references: string[] };

export function FormulaEditor({
  value,
  onChange,
  knownFields,
  rows = 3,
  id,
}: {
  value: string;
  onChange: (v: string) => void;
  knownFields?: string[];
  rows?: number;
  id?: string;
}) {
  const { t } = useI18n();
  const [debounced, setDebounced] = useState(value);
  const preRef = useRef<HTMLPreElement>(null);
  useEffect(() => {
    const h = setTimeout(() => setDebounced(value), 300);
    return () => clearTimeout(h);
  }, [value]);
  const check = useQuery<ValidateResult>({
    queryKey: ["validate", debounced, knownFields?.join(",")],
    queryFn: () => api("/formulas/validate", { method: "POST", body: { expression: debounced, known_fields: knownFields } }),
    enabled: debounced.trim().length > 0,
    staleTime: Infinity,
  });
  const errors = debounced.trim() ? (check.data?.errors ?? []) : [];

  return (
    <div>
      <div className="relative rounded-lg border border-border bg-surface font-mono text-sm focus-within:outline-2 focus-within:outline-ring">
        <pre ref={preRef} aria-hidden className="pointer-events-none m-0 overflow-hidden whitespace-pre-wrap break-words px-3 py-2">
          {highlight(value)}
          {"\n"}
        </pre>
        <textarea
          id={id}
          value={value}
          rows={rows}
          spellCheck={false}
          onChange={(e) => onChange(e.target.value)}
          onScroll={(e) => preRef.current && (preRef.current.scrollTop = e.currentTarget.scrollTop)}
          className="absolute inset-0 resize-none overflow-auto whitespace-pre-wrap break-words bg-transparent px-3 py-2 text-transparent caret-foreground outline-none"
          aria-invalid={errors.length > 0}
          aria-label={t("expression")}
        />
      </div>
      <div className="mt-1 min-h-5 text-xs">
        {errors.map((e, i) => (
          <div key={i} className="text-danger">
            {e.message}
            {e.position != null && ` (@${e.position + 1})`}
          </div>
        ))}
        {check.data?.valid && debounced === value && <span className="text-success">✓ {t("validFormula")}</span>}
      </div>
    </div>
  );
}

export type FnDoc = {
  name: string;
  alias_of: string | null;
  category: string;
  signature: string;
  description_en: string;
  description_gu: string;
  example: string;
};

export function useFunctionDocs() {
  return useQuery<FnDoc[]>({ queryKey: ["formula-functions"], queryFn: () => api("/formulas/functions", { auth: false }), staleTime: Infinity });
}

export function FunctionPalette({ onInsert }: { onInsert: (text: string) => void }) {
  const { t, lang } = useI18n();
  const docs = useFunctionDocs();
  const [q, setQ] = useState("");
  const items = (docs.data ?? []).filter(
    (d) => !d.alias_of && (!q || d.name.includes(q.toUpperCase()) || d.description_en.toLowerCase().includes(q.toLowerCase()) || d.description_gu.includes(q)),
  );
  const categories = [...new Set(items.map((d) => d.category))];
  return (
    <div className="flex h-full flex-col">
      <input
        value={q}
        onChange={(e) => setQ(e.target.value)}
        placeholder={t("search")}
        className="mb-2 h-9 rounded-lg border border-border bg-surface px-3 text-sm"
      />
      <div className="flex-1 overflow-auto">
        {categories.map((c) => (
          <div key={c} className="mb-3">
            <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">{c}</div>
            {items
              .filter((d) => d.category === c)
              .map((d) => (
                <button
                  key={d.name}
                  type="button"
                  onClick={() => onInsert(d.signature.replace(/\(.*\)/, "("))}
                  className={cn("block w-full rounded-md px-2 py-1.5 text-left hover:bg-surface-2")}
                  title={d.example}
                >
                  <div className="font-mono text-xs font-semibold text-primary">{d.signature}</div>
                  <div className="text-xs text-muted">{lang === "gu" ? d.description_gu : d.description_en}</div>
                </button>
              ))}
          </div>
        ))}
      </div>
    </div>
  );
}
