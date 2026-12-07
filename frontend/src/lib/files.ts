// Types and helpers for document management (mirrors backend app/api/files.py).

import { api } from "@/lib/api";

export type StoredFileInfo = {
  id: string;
  sha256: string;
  size_bytes: number;
  mime_type: string;
  original_name: string;
  inline: boolean;
};

export type DocumentRec = {
  id: string;
  version: number;
  title: string;
  category: string;
  description: string | null;
  linked_entity: string | null;
  linked_id: string | null;
  tags: string[];
  document_date: string | null;
  current_version: number;
  deleted_at: string | null;
  deletion_reason: string | null;
  updated_at: string;
  file: StoredFileInfo | null;
};

export type DocVersion = {
  id: string;
  version_no: number;
  original_name: string;
  note: string | null;
  uploaded_by: string | null;
  updated_at: string;
  file: StoredFileInfo | null;
};

export type UploadResult = { document: DocumentRec; duplicates: { id: string; title: string }[] };

export type FilesConfig = {
  max_bytes: number;
  allowed_mime: string[];
  inline_mime: string[];
  linkable: string[];
  categories: string[];
};

export type RetentionPolicy = {
  id: string;
  version: number;
  category: string;
  label_en: string;
  label_gu: string | null;
  keep_years: number | null;
  reference: string | null;
  note: string | null;
  status: "draft" | "approved" | "retired";
  approval_note: string | null;
};

export type RetentionReport = {
  as_of: string;
  past_retention: {
    id: string;
    title: string;
    category: string;
    basis_date: string;
    keep_years: number;
    retain_until: string;
    days_past: number;
  }[];
  kept_forever: number;
  categories_without_policy: { category: string; documents: number }[];
  notice_en: string;
  notice_gu: string;
};

export const CATEGORY_LABELS: Record<string, [string, string]> = {
  service_book: ["Service book", "સેવાપોથી"],
  appointment_order: ["Appointment/transfer orders", "નિમણૂક/બદલી હુકમ"],
  pension_case: ["Pension case", "પેન્શન કેસ"],
  leave_application: ["Leave application", "રજા અરજી"],
  salary_bill: ["Salary bill", "પગાર બિલ"],
  correspondence: ["Correspondence", "પત્રવ્યવહાર"],
  certificate: ["Certificate", "પ્રમાણપત્ર"],
  other: ["Other", "અન્ય"],
};

export const ENTITY_LABELS: Record<string, [string, string]> = {
  employee: ["Employee", "કર્મચારી"],
  service_event: ["Service book entry", "સેવાપોથી નોંધ"],
  pension_case: ["Pension case", "પેન્શન કેસ"],
  leave_application: ["Leave application", "રજા અરજી"],
  school: ["School", "શાળા"],
};

export const label = (map: Record<string, [string, string]>, key: string | null | undefined, lang: string) => {
  if (!key) return "—";
  const x = map[key];
  return x ? x[lang === "en" ? 0 : 1] : key;
};

export const fmtSize = (n: number) =>
  n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${(n / 1024).toFixed(1)} KB` : `${(n / (1024 * 1024)).toFixed(1)} MB`;

export async function fetchBlob(docId: string, version: number | undefined, mode: "preview" | "download") {
  const r = await api<Response>(`/files/documents/${docId}/${mode}`, { raw: true, query: { version } });
  return r.blob();
}

export async function downloadVersion(docId: string, version: number | undefined, filename: string) {
  const blob = await fetchBlob(docId, version, "download");
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
