"use client";

// Shared document-management widgets: drop zone, preview, document detail (versions),
// and the attachment list used on service-book entries.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Eye, Paperclip, Trash2, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Dialog, Empty, Field, Input, Spinner, Textarea, cn } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import {
  CATEGORY_LABELS,
  type DocVersion,
  type DocumentRec,
  type UploadResult,
  downloadVersion,
  fetchBlob,
  fmtSize,
  label,
} from "@/lib/files";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

export function DropZone({ onFile, disabled, testId }: { onFile: (f: File) => void; disabled?: boolean; testId?: string }) {
  const { t } = useI18n();
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  return (
    <div
      role="button"
      tabIndex={0}
      data-testid={testId}
      onClick={() => !disabled && input.current?.click()}
      onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && !disabled && input.current?.click()}
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        const f = e.dataTransfer.files?.[0];
        if (f && !disabled) onFile(f);
      }}
      className={cn(
        "flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border-2 border-dashed px-4 py-6 text-center text-sm text-muted",
        over ? "border-primary bg-accent" : "border-border hover:bg-surface-2",
        disabled && "cursor-not-allowed opacity-60",
      )}
    >
      <Upload size={20} />
      {t("dropFilesHere")}
      <input
        ref={input}
        type="file"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) onFile(f);
          e.target.value = "";
        }}
      />
    </div>
  );
}

export function DuplicateNote({ result }: { result: UploadResult | null }) {
  const { t } = useI18n();
  if (!result?.duplicates.length) return null;
  return (
    <Alert tone="warning">
      {t("duplicateFile")} {result.duplicates.map((d) => d.title).join(", ")}
    </Alert>
  );
}

function useBlobUrl(docId: string, version: number | undefined, enabled: boolean) {
  const q = useQuery({
    queryKey: ["file-preview", docId, version ?? "current"],
    queryFn: async () => URL.createObjectURL(await fetchBlob(docId, version, "preview")),
    enabled,
    gcTime: 0,
    staleTime: Infinity,
  });
  const url = q.data;
  useEffect(() => () => void (url && URL.revokeObjectURL(url)), [url]);
  return q;
}

export function PreviewDialog({
  doc,
  version,
  onClose,
}: {
  doc: { id: string; title: string; file: DocumentRec["file"] } | null;
  version?: { version_no: number; file: DocVersion["file"] };
  onClose: () => void;
}) {
  const { t } = useI18n();
  const file = version?.file ?? doc?.file;
  const inline = !!file?.inline;
  const blob = useBlobUrl(doc?.id ?? "", version?.version_no, !!doc && inline);
  return (
    <Dialog open={!!doc} onClose={onClose} title={doc ? `${t("filePreview")}: ${doc.title}` : ""} wide>
      {!inline ? (
        <Empty>{t("noPreview")}</Empty>
      ) : blob.isLoading ? (
        <Empty>
          <Spinner />
        </Empty>
      ) : blob.isError ? (
        <Alert tone="danger">{errorText(blob.error)}</Alert>
      ) : file?.mime_type === "application/pdf" ? (
        <iframe src={blob.data} title={doc?.title} className="h-[60vh] w-full rounded border border-border" />
      ) : (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={blob.data} alt={doc?.title ?? ""} className="mx-auto max-h-[60vh] max-w-full" />
      )}
      {doc && file && (
        <div className="mt-4 flex justify-end">
          <Button variant="secondary" onClick={() => downloadVersion(doc.id, version?.version_no, file.original_name)}>
            <Download size={14} /> {t("download")}
          </Button>
        </div>
      )}
    </Dialog>
  );
}

export function DocumentDialog({ docId, onClose }: { docId: string | null; onClose: () => void }) {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const qc = useQueryClient();
  const [note, setNote] = useState("");
  const [reason, setReason] = useState("");
  const [previewing, setPreviewing] = useState<DocVersion | null>(null);
  const [lastUpload, setLastUpload] = useState<UploadResult | null>(null);
  const detail = useQuery<{ document: DocumentRec; versions: DocVersion[] }>({
    queryKey: ["file-doc", docId],
    queryFn: () => api(`/files/documents/${docId}`),
    enabled: !!docId,
  });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["file-doc", docId] });
    qc.invalidateQueries({ queryKey: ["files"] });
    qc.invalidateQueries({ queryKey: ["attachments"] });
  };
  const addVersion = useMutation({
    mutationFn: (f: File) => {
      const form = new FormData();
      form.append("file", f);
      if (note.trim()) form.append("note", note.trim());
      return api<UploadResult>(`/files/documents/${docId}/versions`, { method: "POST", form });
    },
    onSuccess: (r) => (refresh(), setNote(""), setLastUpload(r), toast(t("saved"))),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const remove = useMutation({
    mutationFn: () => api(`/files/documents/${docId}/delete`, { method: "POST", body: { reason } }),
    onSuccess: () => (refresh(), setReason(""), onClose()),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const close = () => {
    setLastUpload(null);
    onClose();
  };
  const d = detail.data?.document;
  return (
    <>
      <Dialog open={!!docId} onClose={close} title={d?.title ?? t("versions")} wide>
        {detail.isLoading || !d ? (
          <Empty>
            <Spinner />
          </Empty>
        ) : (
          <div className="flex flex-col gap-5">
            <div className="flex flex-wrap gap-2 text-sm">
              <Badge tone="info">{label(CATEGORY_LABELS, d.category, lang)}</Badge>
              {d.document_date && <Badge>{fmtDate(d.document_date)}</Badge>}
              {d.tags.map((tag) => (
                <Badge key={tag}>{tag}</Badge>
              ))}
            </div>
            <section>
              <h3 className="mb-2 font-semibold">{t("versions")}</h3>
              <ul className="divide-y divide-border rounded-lg border border-border" data-testid="file-versions">
                {detail.data!.versions.map((v) => (
                  <li key={v.id} className="flex flex-wrap items-center gap-3 px-4 py-2 text-sm">
                    <Badge tone={v.version_no === d.current_version ? "success" : "neutral"}>
                      {t("version")} {v.version_no}
                    </Badge>
                    <span className="font-medium">{v.original_name}</span>
                    <span className="text-muted tabular">{v.file && fmtSize(v.file.size_bytes)}</span>
                    <span className="text-muted tabular">{new Date(v.updated_at).toLocaleString("en-IN")}</span>
                    {v.note && <span className="text-muted">— {v.note}</span>}
                    <span className="ml-auto flex gap-1">
                      {v.file?.inline && (
                        <Button size="sm" variant="ghost" onClick={() => setPreviewing(v)} aria-label={t("filePreview")}>
                          <Eye size={14} />
                        </Button>
                      )}
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => downloadVersion(d.id, v.version_no, v.original_name)}
                        aria-label={t("download")}
                      >
                        <Download size={14} />
                      </Button>
                    </span>
                  </li>
                ))}
              </ul>
            </section>
            {can("file.write") && (
              <section className="flex flex-col gap-2">
                <h3 className="font-semibold">{t("fileNewVersion")}</h3>
                <Field label={t("versionNote")}>
                  <Input value={note} onChange={(e) => setNote(e.target.value)} maxLength={2000} />
                </Field>
                <DropZone onFile={(f) => addVersion.mutate(f)} disabled={addVersion.isPending} testId="file-version-drop" />
                <DuplicateNote result={lastUpload} />
              </section>
            )}
            {can("file.delete") && (
              <section className="flex flex-col gap-2 border-t border-border pt-4">
                <Field label={t("deleteReason")}>
                  <Textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} />
                </Field>
                <div>
                  <Button variant="danger" disabled={reason.trim().length < 5 || remove.isPending} onClick={() => remove.mutate()}>
                    <Trash2 size={14} /> {t("delete")}
                  </Button>
                </div>
              </section>
            )}
          </div>
        )}
      </Dialog>
      <PreviewDialog doc={previewing && d ? d : null} version={previewing ?? undefined} onClose={() => setPreviewing(null)} />
    </>
  );
}

/** Attachments of one service-book entry: list, preview, and upload (drag-drop). */
export function ServiceEventAttachments({ eventId }: { eventId: string }) {
  const { t } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [previewing, setPreviewing] = useState<DocumentRec | null>(null);
  const [openDoc, setOpenDoc] = useState<string | null>(null);
  const list = useQuery<DocumentRec[]>({
    queryKey: ["attachments", eventId],
    queryFn: () => api(`/files/service-events/${eventId}/attachments`),
    enabled: can("file.read"),
  });
  const upload = useMutation({
    mutationFn: (f: File) => {
      const form = new FormData();
      form.append("file", f);
      return api<UploadResult>(`/files/service-events/${eventId}/attachments`, { method: "POST", form });
    },
    onSuccess: () => {
      setAdding(false);
      qc.invalidateQueries({ queryKey: ["attachments", eventId] });
      qc.invalidateQueries({ queryKey: ["files"] });
      toast(t("saved"));
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  if (!can("file.read")) return null;
  const docs = list.data ?? [];
  return (
    <div className="mt-2 flex flex-col gap-2" data-testid="event-attachments">
      <div className="flex flex-wrap items-center gap-2">
        {docs.map((d) => (
          <span key={d.id} className="inline-flex items-center gap-1 rounded-full border border-border px-2 py-0.5 text-xs">
            <Paperclip size={12} />
            <button className="hover:underline" onClick={() => setOpenDoc(d.id)}>
              {d.title}
            </button>
            {d.file?.inline && (
              <button onClick={() => setPreviewing(d)} aria-label={t("filePreview")} className="text-muted hover:text-foreground">
                <Eye size={12} />
              </button>
            )}
          </span>
        ))}
        {can("file.write") && can("service.write") && (
          <Button size="sm" variant="ghost" onClick={() => setAdding((x) => !x)}>
            <Paperclip size={14} /> {t("attach")}
          </Button>
        )}
      </div>
      {adding && <DropZone onFile={(f) => upload.mutate(f)} disabled={upload.isPending} testId="event-attach-drop" />}
      <PreviewDialog doc={previewing} onClose={() => setPreviewing(null)} />
      <DocumentDialog docId={openDoc} onClose={() => setOpenDoc(null)} />
    </div>
  );
}
