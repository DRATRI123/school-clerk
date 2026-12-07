"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, CopyPlus, Eye, Plus } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { DocumentDialog, DropZone, DuplicateNote, PreviewDialog } from "@/components/files";
import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, CardHeader, Dialog, Empty, Field, Input, PageHeader, Select, Spinner, Tabs } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import {
  CATEGORY_LABELS,
  type DocumentRec,
  ENTITY_LABELS,
  type FilesConfig,
  type RetentionPolicy,
  type RetentionReport,
  type UploadResult,
  fmtSize,
  label,
} from "@/lib/files";
import { pick, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

type Tab = "library" | "retention";

function useConfig() {
  return useQuery<FilesConfig>({ queryKey: ["files-config"], queryFn: () => api("/files/config") });
}

function UploadDialog({
  open,
  onClose,
  categories,
  linked,
}: {
  open: boolean;
  onClose: () => void;
  categories: string[];
  linked: { entity: string; id: string } | null;
}) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [category, setCategory] = useState("other");
  const [tags, setTags] = useState("");
  const [docDate, setDocDate] = useState("");
  const [result, setResult] = useState<UploadResult | null>(null);
  const reset = () => {
    setFile(null);
    setTitle("");
    setTags("");
    setDocDate("");
    setResult(null);
  };
  const upload = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.append("file", file!);
      form.append("category", category);
      if (title.trim()) form.append("title", title.trim());
      if (tags.trim()) form.append("tags", tags);
      if (docDate) form.append("document_date", docDate);
      if (linked) {
        form.append("linked_entity", linked.entity);
        form.append("linked_id", linked.id);
      }
      return api<UploadResult>("/files/documents", { method: "POST", form });
    },
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["files"] });
      toast(t("saved"));
      if (r.duplicates.length) {
        setFile(null);
        setResult(r);
      } else {
        reset();
        onClose();
      }
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <Dialog
      open={open}
      onClose={() => {
        reset();
        onClose();
      }}
      title={t("upload")}
    >
      <div className="flex flex-col gap-4">
        <DropZone onFile={(f) => (setFile(f), setResult(null))} testId="file-drop" />
        {file && (
          <p className="text-sm">
            <span className="font-medium">{file.name}</span> <span className="text-muted">({fmtSize(file.size)})</span>
          </p>
        )}
        <DuplicateNote result={result} />
        <Field label={t("fileTitle")}>
          <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder={file?.name} maxLength={300} />
        </Field>
        <Field label={t("category")}>
          <Select value={category} onChange={(e) => setCategory(e.target.value)}>
            {categories.map((c) => (
              <option key={c} value={c}>
                {label(CATEGORY_LABELS, c, lang)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("documentDate")}>
          <Input type="date" value={docDate} onChange={(e) => setDocDate(e.target.value)} />
        </Field>
        <Field label={t("tags")}>
          <Input value={tags} onChange={(e) => setTags(e.target.value)} />
        </Field>
        {linked && (
          <p className="text-sm text-muted">
            {t("linkedRecord")}: {label(ENTITY_LABELS, linked.entity, lang)}
          </p>
        )}
        <Button onClick={() => upload.mutate()} disabled={!file || upload.isPending}>
          {t("upload")}
        </Button>
      </div>
    </Dialog>
  );
}

function Library() {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const params = useSearchParams();
  const linkedEntity = params.get("entity") ?? "";
  const linkedId = params.get("id") ?? "";
  const config = useConfig();
  const [category, setCategory] = useState("");
  const [entity, setEntity] = useState(linkedEntity);
  const [q, setQ] = useState("");
  const [uploading, setUploading] = useState(false);
  const [openDoc, setOpenDoc] = useState<string | null>(null);
  const [previewing, setPreviewing] = useState<DocumentRec | null>(null);
  const docs = useQuery<DocumentRec[]>({
    queryKey: ["files", category, entity, linkedId, q],
    queryFn: () =>
      api("/files/documents", {
        query: { category, linked_entity: entity, linked_id: linkedEntity && entity === linkedEntity ? linkedId : undefined, q },
      }),
  });
  const categories = config.data?.categories ?? Object.keys(CATEGORY_LABELS);
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end gap-3">
        <Select value={category} onChange={(e) => setCategory(e.target.value)} className="w-56" aria-label={t("category")}>
          <option value="">{t("allCategories")}</option>
          {categories.map((c) => (
            <option key={c} value={c}>
              {label(CATEGORY_LABELS, c, lang)}
            </option>
          ))}
        </Select>
        <Select value={entity} onChange={(e) => setEntity(e.target.value)} className="w-56" aria-label={t("linkedRecord")}>
          <option value="">{t("linkedRecord")}: —</option>
          {(config.data?.linkable ?? Object.keys(ENTITY_LABELS)).map((x) => (
            <option key={x} value={x}>
              {label(ENTITY_LABELS, x, lang)}
            </option>
          ))}
        </Select>
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("search")} className="w-64" />
        {can("file.write") && (
          <Button onClick={() => setUploading(true)} className="ml-auto">
            <Plus size={14} /> {t("upload")}
          </Button>
        )}
      </div>
      {config.data && (
        <p className="text-xs text-muted">
          {t("maxSize")}: {fmtSize(config.data.max_bytes)}
        </p>
      )}
      <Card>
        {docs.isLoading ? (
          <Empty>
            <Spinner />
          </Empty>
        ) : docs.isError ? (
          <Alert tone="danger">{errorText(docs.error)}</Alert>
        ) : !docs.data?.length ? (
          <Empty>{t("noData")}</Empty>
        ) : (
          <table className="w-full text-sm">
            <tbody>
              {docs.data.map((d) => (
                <tr key={d.id} className="border-t border-border first:border-0" data-testid="file-row">
                  <td className="px-5 py-2">
                    <button className="font-medium hover:underline" onClick={() => setOpenDoc(d.id)}>
                      {d.title}
                    </button>
                    <div className="text-xs text-muted">
                      {[d.file?.original_name, d.file && fmtSize(d.file.size_bytes), d.tags.join(", ")].filter(Boolean).join(" · ")}
                    </div>
                  </td>
                  <td className="px-2">
                    <Badge tone="info">{label(CATEGORY_LABELS, d.category, lang)}</Badge>
                  </td>
                  <td className="px-2 text-muted">{d.linked_entity ? label(ENTITY_LABELS, d.linked_entity, lang) : ""}</td>
                  <td className="px-2 tabular">{d.document_date ? fmtDate(d.document_date) : ""}</td>
                  <td className="px-2">
                    <Badge>
                      {t("version")} {d.current_version}
                    </Badge>
                  </td>
                  <td className="whitespace-nowrap px-5 text-right">
                    {d.file?.inline && (
                      <Button size="sm" variant="ghost" onClick={() => setPreviewing(d)} aria-label={t("filePreview")}>
                        <Eye size={14} />
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <UploadDialog
        open={uploading}
        onClose={() => setUploading(false)}
        categories={categories}
        linked={linkedEntity && linkedId ? { entity: linkedEntity, id: linkedId } : null}
      />
      <DocumentDialog docId={openDoc} onClose={() => setOpenDoc(null)} />
      <PreviewDialog doc={previewing} onClose={() => setPreviewing(null)} />
    </div>
  );
}

const POLICY_TONE = { draft: "warning", approved: "success", retired: "neutral" } as const;

function Retention() {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const qc = useQueryClient();
  const [asOf, setAsOf] = useState("");
  const [approving, setApproving] = useState<RetentionPolicy | null>(null);
  const [note, setNote] = useState("");
  const policies = useQuery<RetentionPolicy[]>({ queryKey: ["retention-policies"], queryFn: () => api("/files/retention/policies") });
  const report = useQuery<RetentionReport>({
    queryKey: ["retention-report", asOf],
    queryFn: () => api("/files/retention/report", { query: { as_of: asOf } }),
  });
  const done = () => {
    qc.invalidateQueries({ queryKey: ["retention-policies"] });
    qc.invalidateQueries({ queryKey: ["retention-report"] });
    qc.invalidateQueries({ queryKey: ["files-config"] });
  };
  const importSample = useMutation({
    mutationFn: () => api("/files/retention/policies/import-sample", { method: "POST" }),
    onSuccess: () => (done(), toast(t("saved"))),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const approve = useMutation({
    mutationFn: () => api(`/files/retention/policies/${approving!.id}/approve`, { method: "POST", body: { note } }),
    onSuccess: () => (done(), setApproving(null), setNote(""), toast(t("approved"))),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const manage = can("file.retention.manage");
  const rep = report.data;
  return (
    <div className="flex flex-col gap-6">
      <Card>
        <CardHeader
          title={t("retentionPolicies")}
          actions={
            manage && (
              <Button size="sm" variant="secondary" onClick={() => importSample.mutate()} disabled={importSample.isPending}>
                <CopyPlus size={14} /> {t("importRetentionSample")}
              </Button>
            )
          }
        />
        {!policies.data?.length ? (
          <Empty>{policies.isLoading ? <Spinner /> : t("noData")}</Empty>
        ) : (
          <table className="w-full text-sm">
            <tbody>
              {policies.data.map((p) => (
                <tr key={p.id} className="border-t border-border first:border-0">
                  <td className="px-5 py-2">
                    <div className="font-medium">{pick(p, "label", lang)}</div>
                    <div className="text-xs text-muted">
                      {[p.category, p.reference, p.note].filter(Boolean).join(" · ")}
                    </div>
                  </td>
                  <td className="px-2 tabular">{p.keep_years === null ? t("keepForever") : `${p.keep_years} ${t("year")}`}</td>
                  <td className="px-2">
                    <Badge tone={POLICY_TONE[p.status]}>{t(p.status === "retired" ? "cancelled" : p.status)}</Badge>
                  </td>
                  <td className="px-5 text-right">
                    {p.status === "draft" && manage && (
                      <Button size="sm" onClick={() => setApproving(p)}>
                        <BadgeCheck size={14} /> {t("approve")}
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <Card>
        <CardHeader
          title={t("pastRetention")}
          actions={<Input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} aria-label={t("asOf")} />}
        />
        <div className="flex flex-col gap-3 p-5">
          {rep && <Alert tone="warning">{lang === "gu" ? rep.notice_gu : rep.notice_en}</Alert>}
          {rep?.categories_without_policy.length ? (
            <p className="text-sm text-muted">
              {t("noPolicyFor")} {rep.categories_without_policy.map((c) => `${label(CATEGORY_LABELS, c.category, lang)} (${c.documents})`).join(", ")}
            </p>
          ) : null}
          {!rep ? (
            <Spinner />
          ) : !rep.past_retention.length ? (
            <Empty>{t("noData")}</Empty>
          ) : (
            <table className="w-full text-sm" data-testid="retention-report">
              <thead className="text-left text-xs text-muted">
                <tr>
                  <th className="py-1">{t("fileTitle")}</th>
                  <th>{t("category")}</th>
                  <th>{t("documentDate")}</th>
                  <th>{t("retainUntil")}</th>
                </tr>
              </thead>
              <tbody>
                {rep.past_retention.map((r) => (
                  <tr key={r.id} className="border-t border-border">
                    <td className="py-1.5">{r.title}</td>
                    <td>{label(CATEGORY_LABELS, r.category, lang)}</td>
                    <td className="tabular">{fmtDate(r.basis_date)}</td>
                    <td className="tabular">{fmtDate(r.retain_until)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </Card>
      <Dialog open={!!approving} onClose={() => setApproving(null)} title={t("approve")}>
        <div className="flex flex-col gap-4">
          <p className="text-sm">
            {approving && pick(approving, "label", lang)} —{" "}
            {approving?.keep_years === null ? t("keepForever") : `${approving?.keep_years} ${t("year")}`}
          </p>
          <Field label={t("reference")}>
            <Input value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <Button onClick={() => approve.mutate()} disabled={note.trim().length < 5 || approve.isPending}>
            {t("approve")}
          </Button>
        </div>
      </Dialog>
    </div>
  );
}

function FilesPage() {
  const { t } = useI18n();
  const [tab, setTab] = useState<Tab>("library");
  return (
    <>
      <PageHeader title={t("files")} sub={t("filesSub")} />
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[
          { id: "library", label: t("library") },
          { id: "retention", label: t("retention") },
        ]}
      />
      {tab === "library" ? <Library /> : <Retention />}
    </>
  );
}

export default function Page() {
  return (
    <Suspense>
      <FilesPage />
    </Suspense>
  );
}
