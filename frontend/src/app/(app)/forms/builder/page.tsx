"use client";

import {
  DndContext,
  type DragEndEvent,
  DragOverlay,
  type DragStartEvent,
  PointerSensor,
  KeyboardSensor,
  useDraggable,
  useDroppable,
  useSensor,
  useSensors,
} from "@dnd-kit/core";
import { arrayMove, SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, GripVertical, Redo2, Save, Trash2, Undo2 } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";

import { PropertiesPanel } from "@/components/builder/properties";
import { FormPreview, usePreview } from "@/components/builder/preview";
import { EMPTY_FORM, FIELD_TYPES, type FieldDef, type FormDef, newField, TYPE_INFO, withLayout } from "@/components/builder/types";
import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, cn, Field, Input, Select, Spinner, Tabs } from "@/components/ui";
import { api } from "@/lib/api";
import { pick, useI18n } from "@/lib/i18n";

// ---------------------------------------------------------------- history
function useHistory<T>(initial: T) {
  const [state, setState] = useState({ past: [] as T[], present: initial, future: [] as T[] });
  const set = useCallback((next: T | ((p: T) => T), coalesce = false) => {
    setState((s) => {
      const value = typeof next === "function" ? (next as (p: T) => T)(s.present) : next;
      if (value === s.present) return s;
      // typing into one input coalesces into a single undo step
      const past = coalesce && s.past.length ? s.past : [...s.past, s.present].slice(-100);
      return { past, present: value, future: [] };
    });
  }, []);
  const undo = useCallback(
    () => setState((s) => (s.past.length ? { past: s.past.slice(0, -1), present: s.past[s.past.length - 1], future: [s.present, ...s.future] } : s)),
    [],
  );
  const redo = useCallback(
    () => setState((s) => (s.future.length ? { past: [...s.past, s.present], present: s.future[0], future: s.future.slice(1) } : s)),
    [],
  );
  const reset = useCallback((v: T) => setState({ past: [], present: v, future: [] }), []);
  return { value: state.present, set, undo, redo, reset, canUndo: state.past.length > 0, canRedo: state.future.length > 0 };
}

// ---------------------------------------------------------------- dnd pieces
function PaletteItem({ type }: { type: string }) {
  const { lang } = useI18n();
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({ id: `palette:${type}`, data: { from: "palette", type } });
  const info = TYPE_INFO[type];
  return (
    <button
      ref={setNodeRef}
      type="button"
      {...attributes}
      {...listeners}
      data-testid={`palette-${type}`}
      className={cn(
        "flex w-full cursor-grab items-center gap-2 rounded-md border border-border bg-surface px-2 py-1.5 text-left text-sm hover:border-primary",
        isDragging && "opacity-40",
      )}
    >
      <GripVertical size={14} className="text-muted" />
      {lang === "gu" ? info.gu : info.en}
    </button>
  );
}

function CanvasField({
  f,
  selected,
  onSelect,
  onDelete,
  onDuplicate,
  hasError,
}: {
  f: FieldDef;
  selected: boolean;
  onSelect: () => void;
  onDelete: () => void;
  onDuplicate: () => void;
  hasError: boolean;
}) {
  const { lang, t } = useI18n();
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: f.key, data: { from: "canvas" } });
  const span = f.width ?? 12;
  return (
    <div
      ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(transform), transition, gridColumn: `span ${span} / span ${span}` }}
      onClick={onSelect}
      data-testid={`canvas-${f.key}`}
      className={cn(
        "group relative flex items-start gap-2 rounded-lg border bg-surface p-3 text-sm",
        selected ? "border-primary ring-2 ring-primary/25" : "border-border hover:border-primary/50",
        hasError && "border-danger",
        isDragging && "z-10 opacity-60",
      )}
    >
      <button type="button" {...attributes} {...listeners} aria-label="Drag" className="mt-0.5 cursor-grab text-muted">
        <GripVertical size={16} />
      </button>
      <div className="min-w-0 flex-1">
        <div className="truncate font-medium">
          {pick(f, "label", lang)}
          {f.required && <span className="text-danger"> *</span>}
        </div>
        <div className="flex flex-wrap items-center gap-1 text-xs text-muted">
          <code>{f.key}</code>
          <Badge>{lang === "gu" ? TYPE_INFO[f.type]?.gu : TYPE_INFO[f.type]?.en}</Badge>
          {f.formula && <Badge tone="info">ƒx</Badge>}
          {f.source && <Badge tone="success">{f.source}</Badge>}
          {f.visible_if && <Badge tone="warning">if</Badge>}
        </div>
        {f.formula && <code className="mt-1 block truncate text-xs text-primary">= {f.formula}</code>}
      </div>
      <div className="flex opacity-0 transition-opacity group-hover:opacity-100">
        <button type="button" aria-label={t("duplicate")} className="rounded p-1 hover:bg-surface-2" onClick={(e) => (e.stopPropagation(), onDuplicate())}>
          <Copy size={14} />
        </button>
        <button type="button" aria-label={t("delete")} className="rounded p-1 text-danger hover:bg-surface-2" onClick={(e) => (e.stopPropagation(), onDelete())}>
          <Trash2 size={14} />
        </button>
      </div>
    </div>
  );
}

function Canvas({ children, empty }: { children: React.ReactNode; empty: boolean }) {
  const { t } = useI18n();
  const { setNodeRef, isOver } = useDroppable({ id: "canvas" });
  return (
    <div
      ref={setNodeRef}
      data-testid="canvas"
      className={cn(
        "grid min-h-64 grid-cols-12 content-start gap-2 rounded-xl border-2 border-dashed p-3 transition-colors",
        isOver ? "border-primary bg-accent" : "border-border",
      )}
    >
      {empty ? <div className="col-span-12 self-center py-16 text-center text-sm text-muted">{t("dropHere")}</div> : children}
    </div>
  );
}

// ---------------------------------------------------------------- page
function Builder() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const router = useRouter();
  const qc = useQueryClient();
  const params = useSearchParams();
  const id = params.get("id");

  const hist = useHistory<FormDef>(EMPTY_FORM);
  const def = hist.value;
  const [selected, setSelected] = useState<string | null>(null);
  const [dragType, setDragType] = useState<string | null>(null);
  const [panel, setPanel] = useState<"properties" | "preview" | "analysis">("properties");
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [employeeId, setEmployeeId] = useState("");
  const [version, setVersion] = useState<number | undefined>();

  const existing = useQuery({ queryKey: ["form-definition", id], queryFn: () => api(`/data/form-definitions/${id}`), enabled: !!id });
  // load the stored definition once per fetched record (state adjusted during render, not in an effect)
  const [loaded, setLoaded] = useState<unknown>(null);
  if (existing.data && existing.data !== loaded) {
    setLoaded(existing.data);
    hist.reset(withLayout({ ...EMPTY_FORM, ...existing.data.definition }));
    setVersion(existing.data.version);
  }

  const employees = useQuery({ queryKey: ["employees-pick"], queryFn: () => api("/data/employees", { query: { limit: 100 } }) });
  const preview = usePreview(withLayout(def), values, employeeId);
  const analysis = preview.data?.analysis;
  const errorFields = new Set((analysis?.errors ?? []).map((e) => e.field.split(".")[0]));

  // keyboard shortcuts: Ctrl+Z / Ctrl+Shift+Z / Ctrl+Y
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (el.closest("input, textarea, select")) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) hist.redo();
        else hist.undo();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") {
        e.preventDefault();
        hist.redo();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [hist]);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const keys = def.fields.map((f) => f.key);
  const updateField = (key: string, patch: Partial<FieldDef>) => {
    hist.set(
      (d) => ({
        ...d,
        fields: d.fields.map((f) => {
          if (f.key !== key) return f;
          const next = { ...f, ...patch };
          if (patch.type && patch.type !== "repeating_table") next.columns = null;
          if (patch.type === "formula" && !next.formula) next.formula = "0";
          return next;
        }),
      }),
      true,
    );
    if (patch.key && patch.key !== key) setSelected(patch.key);
  };
  const insertField = (type: string, index: number) => {
    const f = newField(type, keys);
    hist.set((d) => {
      const fields = [...d.fields];
      fields.splice(index, 0, f);
      return { ...d, fields };
    });
    setSelected(f.key);
    setPanel("properties");
  };

  const onDragStart = (e: DragStartEvent) => setDragType((e.active.data.current?.type as string) ?? null);
  const onDragEnd = (e: DragEndEvent) => {
    setDragType(null);
    const { active, over } = e;
    if (!over) return;
    if (active.data.current?.from === "palette") {
      const idx = over.id === "canvas" ? def.fields.length : Math.max(0, keys.indexOf(String(over.id)));
      insertField(active.data.current.type as string, idx);
    } else if (active.id !== over.id && over.id !== "canvas") {
      hist.set((d) => ({ ...d, fields: arrayMove(d.fields, keys.indexOf(String(active.id)), keys.indexOf(String(over.id))) }));
    }
  };

  const save = useMutation({
    mutationFn: async () => {
      const definition = withLayout(def);
      // server-side structural check first so a broken definition is never stored
      const check = await api<{ errors: unknown[] }>("/forms/analyze", { method: "POST", body: definition });
      if (check.errors.length) throw new Error(`${check.errors.length} formula/mapping problem(s) — see ${t("dependencies")}`);
      const fields = { key: definition.key, title_en: definition.title_en, title_gu: definition.title_gu, definition };
      if (id) return api(`/data/form-definitions/${id}`, { method: "PATCH", body: { fields, expected_version: version } });
      return api("/data/form-definitions", { method: "POST", body: { id: crypto.randomUUID(), fields } });
    },
    onSuccess: (rec) => {
      toast(t("saved"));
      setVersion(rec.version);
      qc.invalidateQueries({ queryKey: ["form-definitions"] });
      if (!id) router.replace(`/forms/builder/?id=${rec.id}`);
    },
    onError: (e) => {
      setPanel("analysis");
      toast(errorText(e), "danger");
    },
  });

  const sel = def.fields.find((f) => f.key === selected) ?? null;
  if (id && existing.isLoading) return <Spinner />;

  return (
    <DndContext sensors={sensors} onDragStart={onDragStart} onDragEnd={onDragEnd}>
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <Field label={t("formTitle")} className="min-w-56 flex-1">
          <Input
            value={(lang === "gu" ? def.title_gu : def.title_en) ?? ""}
            onChange={(e) => hist.set((d) => ({ ...d, [lang === "gu" ? "title_gu" : "title_en"]: e.target.value }), true)}
          />
        </Field>
        <Field label={t("formKey")} className="w-48">
          <Input
            value={def.key}
            className="font-mono"
            onChange={(e) => hist.set((d) => ({ ...d, key: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, "_") }), true)}
          />
        </Field>
        <div className="flex gap-2">
          <Button variant="secondary" onClick={hist.undo} disabled={!hist.canUndo} aria-label={t("undo")} title={`${t("undo")} (Ctrl+Z)`}>
            <Undo2 size={16} />
          </Button>
          <Button variant="secondary" onClick={hist.redo} disabled={!hist.canRedo} aria-label={t("redo")} title={`${t("redo")} (Ctrl+Y)`}>
            <Redo2 size={16} />
          </Button>
          <Button onClick={() => save.mutate()} disabled={save.isPending || !def.fields.length} data-testid="save-form">
            {save.isPending ? <Spinner /> : <Save size={16} />} {t("save")}
          </Button>
        </div>
      </div>

      <div className="grid gap-4 xl:grid-cols-[200px_1fr_380px]">
        <Card className="h-fit p-3 xl:sticky xl:top-20">
          <div className="mb-2 text-sm font-semibold">{t("palette")}</div>
          {(["basic", "selection", "advanced"] as const).map((g) => (
            <div key={g} className="mb-3 flex flex-col gap-1">
              <div className="text-xs uppercase tracking-wide text-muted">{g}</div>
              {FIELD_TYPES.filter((x) => x.group === g).map((x) => (
                <PaletteItem key={x.type} type={x.type} />
              ))}
            </div>
          ))}
        </Card>

        <div>
          <SortableContext items={keys} strategy={verticalListSortingStrategy}>
            <Canvas empty={!def.fields.length}>
              {def.fields.map((f) => (
                <CanvasField
                  key={f.key}
                  f={f}
                  selected={f.key === selected}
                  hasError={errorFields.has(f.key)}
                  onSelect={() => (setSelected(f.key), setPanel("properties"))}
                  onDelete={() => {
                    hist.set((d) => ({ ...d, fields: d.fields.filter((x) => x.key !== f.key) }));
                    if (selected === f.key) setSelected(null);
                  }}
                  onDuplicate={() => {
                    const copy = { ...structuredClone(f), key: newField(f.type, keys).key };
                    hist.set((d) => {
                      const fields = [...d.fields];
                      fields.splice(keys.indexOf(f.key) + 1, 0, copy);
                      return { ...d, fields };
                    });
                    setSelected(copy.key);
                  }}
                />
              ))}
            </Canvas>
          </SortableContext>
          <p className="mt-2 text-xs text-muted">{t("previewNotice")}</p>
        </div>

        <Card className="h-fit p-4 xl:sticky xl:top-20 xl:max-h-[calc(100vh-6rem)] xl:overflow-auto">
          <Tabs
            value={panel}
            onChange={setPanel}
            tabs={[
              { id: "properties", label: t("properties") },
              { id: "preview", label: t("preview") },
              { id: "analysis", label: `${t("dependencies")}${analysis?.errors.length ? ` (${analysis.errors.length})` : ""}` },
            ]}
          />
          {panel === "properties" &&
            (sel ? <PropertiesPanel field={sel} allKeys={keys} onChange={(p) => updateField(sel.key, p)} /> : <p className="text-sm text-muted">{t("selectField")}</p>)}
          {panel === "preview" && (
            <div className="flex flex-col gap-4">
              <Field label={t("previewEmployee")}>
                <Select value={employeeId} onChange={(e) => setEmployeeId(e.target.value)}>
                  <option value="">—</option>
                  {(employees.data?.items ?? []).map((e: { id: string; name_gu?: string; name_en?: string; employee_code?: string }) => (
                    <option key={e.id} value={e.id}>
                      {(lang === "gu" ? e.name_gu || e.name_en : e.name_en || e.name_gu) ?? ""} {e.employee_code && `(${e.employee_code})`}
                    </option>
                  ))}
                </Select>
              </Field>
              <FormPreview def={def} values={values} setValues={setValues} result={preview.data} error={preview.error} />
            </div>
          )}
          {panel === "analysis" && (
            <div className="flex flex-col gap-4 text-sm">
              {analysis?.errors.length ? (
                <Alert tone="danger">
                  <ul className="list-disc pl-4">
                    {analysis.errors.map((e, i) => (
                      <li key={i}>
                        <code>{e.field}</code>: {e.message}
                      </li>
                    ))}
                  </ul>
                </Alert>
              ) : (
                analysis && <Alert>✓ {t("validFormula")}</Alert>
              )}
              <div>
                <div className="mb-1 font-semibold">{t("dependencies")}</div>
                <ol className="list-decimal pl-5">
                  {(analysis?.evaluation_order ?? []).map((k) => (
                    <li key={k}>
                      <code>{k}</code>
                      {analysis?.dependencies[k]?.length ? <span className="text-muted"> ← {analysis.dependencies[k].join(", ")}</span> : null}
                    </li>
                  ))}
                </ol>
              </div>
              <div>
                <div className="mb-1 font-semibold">{t("mappings")}</div>
                {(analysis?.mappings ?? []).map((m) => (
                  <div key={m.destination} className="flex items-center gap-2">
                    <code className="text-xs">{m.source}</code> → <code className="text-xs">{m.destination}</code>
                    <Badge tone={m.status === "ok" ? "success" : "danger"}>{m.status}</Badge>
                    <Badge>{m.mode}</Badge>
                  </div>
                ))}
              </div>
            </div>
          )}
        </Card>
      </div>
      <DragOverlay>
        {dragType && (
          <div className="rounded-md border border-primary bg-surface px-3 py-2 text-sm shadow-lg">
            {lang === "gu" ? TYPE_INFO[dragType]?.gu : TYPE_INFO[dragType]?.en}
          </div>
        )}
      </DragOverlay>
    </DndContext>
  );
}

export default function BuilderPage() {
  return (
    <Suspense fallback={<Spinner />}>
      <Builder />
    </Suspense>
  );
}
