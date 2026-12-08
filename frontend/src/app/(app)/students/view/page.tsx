"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Download, Eye, FileBadge, Pencil } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { NumberCell, OfflineBanner, SyncBadge } from "@/components/offline";
import { errorText, useToast } from "@/components/providers";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  Dialog,
  Empty,
  Field,
  Input,
  PageHeader,
  Select,
  Spinner,
  Textarea,
} from "@/components/ui";
import { api, download } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { pick, useI18n } from "@/lib/i18n";
import { localRow, localRows, withFallback, withLocal } from "@/lib/offline";
import {
  CERT_KINDS,
  type Certificate,
  optLabel,
  STUDENT_SECTIONS,
  type Student,
  studentName,
} from "@/lib/school-admin";
import { useSession } from "@/lib/session";

type Enrolment = { id: string; academic_year: string; standard: string; division: string; result: string | null };
type Profile = { student: Student; school: any; certificates: Certificate[]; enrolments?: Enrolment[] };

/** Student profile from the server, or offline from the device (student, school and its
 * certificates; a certificate created on this device shows a provisional number). */
function loadProfile(id: string) {
  return withFallback<Profile>(
    async () => {
      const p = await api<Profile>(`/school/students/${id}`);
      const certificates = await withLocal("student_certificate", p.certificates as any[], { includeNew: (c) => c.student_id === id });
      return { ...p, certificates: certificates as any[] };
    },
    async () => {
      const student = await localRow<Student>("student", id);
      if (!student) return null;
      const certificates = (await localRows("student_certificate"))
        .filter((c) => c.student_id === id)
        .sort((a, b) => String(a.issue_date).localeCompare(String(b.issue_date)));
      return { student, school: await localRow("school", student.school_id), certificates: certificates as any[] };
    },
    { localOnNotFound: true },
  );
}

const fileName = (c: Certificate, ext: string) => `${c.certificate_number.replaceAll("/", "-")}.${ext}`;

function Preview({ cert, onClose }: { cert: Certificate | null; onClose: () => void }) {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const html = useQuery({
    queryKey: ["certificate-html", cert?.id],
    queryFn: async () => (await api<Response>(`/school/certificates/${cert!.id}/html`, { raw: true })).text(),
    enabled: !!cert,
  });
  const templates = useQuery({
    queryKey: ["docx-templates"],
    queryFn: () => api<{ items: any[] }>("/data/document-templates", { query: { limit: 200 } }),
    enabled: !!cert && can("document.generate"),
  });
  const [tpl, setTpl] = useState("");
  const docx = (templates.data?.items ?? []).filter((x) => x.kind === "docx");
  const pdf = useMutation({
    mutationFn: () => download(`/school/certificates/${cert!.id}/pdf`, undefined, fileName(cert!, "pdf")),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const word = useMutation({
    mutationFn: () =>
      download(`/school/certificates/${cert!.id}/render`, { template_id: tpl, format: "docx" }, fileName(cert!, "docx")),
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <Dialog open={!!cert} onClose={onClose} title={cert ? `${cert.certificate_number}` : ""} wide>
      {cert && (
        <div className="flex flex-col gap-3">
          <Alert tone="warning">{lang === "gu" ? cert.notice_gu : cert.notice_en}</Alert>
          {html.isLoading ? (
            <Spinner />
          ) : (
            <iframe
              title={t("preview")}
              sandbox=""
              srcDoc={html.data ?? ""}
              className="h-[55vh] w-full rounded-lg border border-border bg-white"
            />
          )}
          <div className="flex flex-wrap items-center gap-2">
            <Button onClick={() => pdf.mutate()} disabled={pdf.isPending}>
              <Download size={16} /> {pdf.isPending ? t("loading") : t("downloadPdf")}
            </Button>
            {docx.length > 0 && (
              <>
                <Select value={tpl} onChange={(e) => setTpl(e.target.value)} className="w-60" aria-label={t("wordTemplate")}>
                  <option value="">{t("wordTemplate")}…</option>
                  {docx.map((d) => (
                    <option key={d.id} value={d.id}>
                      {pick(d, "name", lang)}
                    </option>
                  ))}
                </Select>
                <Button variant="secondary" disabled={!tpl || word.isPending} onClick={() => word.mutate()}>
                  <Download size={16} /> Word
                </Button>
              </>
            )}
          </div>
        </div>
      )}
    </Dialog>
  );
}

function IssueDialog({
  student,
  kind,
  onClose,
  onIssued,
}: {
  student: Student;
  kind: Certificate["kind"] | null;
  onClose: () => void;
  onIssued: (c: Certificate) => void;
}) {
  const { t, lang } = useI18n();
  const today = new Date().toISOString().slice(0, 10);
  const [v, setV] = useState<Record<string, string>>({ issue_date: today, leaving_date: today, progress: "", conduct: "" });
  const set = (k: string) => (e: { target: { value: string } }) => setV((x) => ({ ...x, [k]: e.target.value }));
  const issue = useMutation({
    mutationFn: () => {
      const body: Record<string, string> = { kind: kind!, issue_date: v.issue_date };
      const keys =
        kind === "lc"
          ? ["leaving_date", "leaving_reason", "progress", "conduct", "standard_studying", "remarks"]
          : kind === "character"
            ? ["conduct", "purpose", "remarks"]
            : ["purpose", "standard_studying", "remarks"];
      for (const k of keys) if (v[k]) body[k] = v[k];
      return api<Certificate>(`/school/students/${student.id}/certificates`, { method: "POST", body });
    },
    onSuccess: onIssued,
  });
  const title = kind ? optLabel([...CERT_KINDS], kind, lang) : "";
  return (
    <Dialog open={!!kind} onClose={onClose} title={title}>
      <form
        className="flex flex-col gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          issue.mutate();
        }}
      >
        <Alert tone="info">{t("certificateFrozen")}</Alert>
        {issue.isError && <Alert tone="danger">{errorText(issue.error)}</Alert>}
        <Field label={t("issueDate")}>
          <Input type="date" value={v.issue_date} onChange={set("issue_date")} required />
        </Field>
        {kind === "lc" && (
          <>
            <Field label={t("leavingDate")}>
              <Input type="date" value={v.leaving_date} onChange={set("leaving_date")} required />
            </Field>
            <Field label={t("leavingReason")}>
              <Input value={v.leaving_reason ?? ""} onChange={set("leaving_reason")} required />
            </Field>
            <Field label={t("progress")}>
              <Input value={v.progress} onChange={set("progress")} placeholder={lang === "gu" ? "સારી" : "Good"} />
            </Field>
          </>
        )}
        {kind !== "bonafide" && (
          <Field label={t("conduct")}>
            <Input value={v.conduct} onChange={set("conduct")} placeholder={lang === "gu" ? "સારી" : "Good"} />
          </Field>
        )}
        {kind !== "character" && (
          <Field
            label={t("standardStudying")}
            hint={[student.current_standard, student.division].filter(Boolean).join(" ")}
          >
            <Input value={v.standard_studying ?? ""} onChange={set("standard_studying")} />
          </Field>
        )}
        {kind !== "lc" && (
          <Field label={t("purpose")}>
            <Input value={v.purpose ?? ""} onChange={set("purpose")} />
          </Field>
        )}
        <Field label={t("remarks")}>
          <Textarea rows={2} value={v.remarks ?? ""} onChange={set("remarks")} />
        </Field>
        <div className="flex gap-2">
          <Button type="submit" disabled={issue.isPending}>
            <FileBadge size={16} /> {t("issueCertificate")}
          </Button>
          <Button type="button" variant="secondary" onClick={onClose}>
            {t("cancel")}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function DuplicateDialog({ cert, onClose, onDone }: { cert: Certificate | null; onClose: () => void; onDone: (c: Certificate) => void }) {
  const { t } = useI18n();
  const [reason, setReason] = useState("");
  const dup = useMutation({
    mutationFn: () => api<Certificate>(`/school/certificates/${cert!.id}/duplicate`, { method: "POST", body: { reason } }),
    onSuccess: (c) => {
      setReason("");
      onDone(c);
    },
  });
  return (
    <Dialog open={!!cert} onClose={onClose} title={`${t("issueDuplicate")}: ${cert?.certificate_number ?? ""}`}>
      <form
        className="flex flex-col gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          dup.mutate();
        }}
      >
        {dup.isError && <Alert tone="danger">{errorText(dup.error)}</Alert>}
        <Field label={t("duplicateReason")}>
          <Textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} minLength={5} required />
        </Field>
        <Button type="submit" disabled={dup.isPending || reason.trim().length < 5}>
          <Copy size={16} /> {t("issueDuplicate")}
        </Button>
      </form>
    </Dialog>
  );
}

function StudentProfile() {
  const id = useSearchParams().get("id");
  const { t, lang } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const qc = useQueryClient();
  const [issueKind, setIssueKind] = useState<Certificate["kind"] | null>(null);
  const [preview, setPreview] = useState<Certificate | null>(null);
  const [dupOf, setDupOf] = useState<Certificate | null>(null);
  const pq = useQuery({ queryKey: ["student", id], queryFn: () => loadProfile(id!), enabled: !!id });
  const q = { ...pq, data: pq.data?.data };
  if (!id) return <Empty>{t("noData")}</Empty>;
  if (q.isLoading) return <Spinner />;
  if (q.isError) return <Alert tone="danger">{errorText(q.error)}</Alert>;
  const { student: s, school, certificates } = q.data!;
  const refresh = (c: Certificate) => {
    qc.invalidateQueries({ queryKey: ["student", id] });
    qc.invalidateQueries({ queryKey: ["students"] });
    toast(`${t("issued")}: ${c.certificate_number}`);
    setPreview(c);
  };
  const hasLc = certificates.some((c) => c.kind === "lc" && !c.is_duplicate);
  return (
    <>
      <OfflineBanner at={pq.data?.offlineAt} />
      <PageHeader
        title={studentName(s, lang)}
        sub={`${t("grNo")} ${s.gr_number} · ${pick(school, "name", lang)}`}
        actions={
          <>
            {can("student.write") && (
              <Link href={`/students/edit/?id=${s.id}`}>
                <Button variant="secondary">
                  <Pencil size={16} /> {t("edit")}
                </Button>
              </Link>
            )}
            {can("certificate.issue") &&
              CERT_KINDS.filter((k) => !(k.value === "lc" && hasLc) && !(k.value === "bonafide" && s.status !== "studying")).map(
                (k) => (
                  <Button key={k.value} variant={k.value === "lc" ? "primary" : "secondary"} onClick={() => setIssueKind(k.value)}>
                    <FileBadge size={16} /> {lang === "gu" ? k.gu : k.en}
                  </Button>
                ),
              )}
          </>
        }
      />
      <div className="flex flex-col gap-6">
        <Card>
          <CardHeader title={t("certificates")} />
          {certificates.length === 0 ? (
            <Empty>{t("noData")}</Empty>
          ) : (
            <table className="w-full text-sm">
              <tbody className="divide-y divide-border">
                {certificates.map((c) => (
                  <tr key={c.id}>
                    <td className="px-4 py-2.5 tabular">
                      <NumberCell row={c} value={c.certificate_number} /> <SyncBadge row={c} />
                    </td>
                    <td className="px-4 py-2.5">
                      {optLabel([...CERT_KINDS], c.kind, lang)}{" "}
                      {c.is_duplicate && <Badge tone="warning">{t("duplicate")} #{c.copy_number}</Badge>}
                    </td>
                    <td className="px-4 py-2.5">{fmtDate(c.issue_date)}</td>
                    <td className="px-4 py-2.5 text-right">
                      <Button size="sm" variant="ghost" onClick={() => setPreview(c)}>
                        <Eye size={14} /> {t("preview")}
                      </Button>
                      {can("certificate.issue") && (
                        <Button size="sm" variant="ghost" onClick={() => setDupOf(c)}>
                          <Copy size={14} /> {t("issueDuplicate")}
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        {(q.data!.enrolments ?? []).length > 0 && (
          <Card>
            <CardHeader title={t("classHistory")} />
            <table className="w-full text-sm">
              <tbody className="divide-y divide-border">
                {q.data!.enrolments!.map((e) => (
                  <tr key={e.id}>
                    <td className="px-4 py-2.5 tabular">{e.academic_year}</td>
                    <td className="px-4 py-2.5">
                      {t("standard")} {e.standard} {e.division}
                    </td>
                    <td className="px-4 py-2.5">{e.result && (
                        <Badge>
                          {e.result === "promoted"
                            ? t("promote")
                            : e.result === "detained"
                              ? t("detain")
                              : e.result === "left"
                                ? t("leftSchool")
                                : e.result === "passed"
                                  ? t("passedOut")
                                  : e.result}
                        </Badge>
                      )}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        )}
        {STUDENT_SECTIONS.map((section) => (
          <Card key={section.id}>
            <CardHeader title={lang === "gu" ? section.gu : section.en} />
            <dl className="grid gap-x-6 gap-y-3 p-5 sm:grid-cols-2 lg:grid-cols-3">
              {section.fields.map((f) => {
                const raw = s[f.key];
                let value = raw == null || raw === "" ? "—" : String(raw);
                if (f.type === "date" && raw) value = fmtDate(raw);
                if (f.options && raw) value = optLabel(f.options, raw, lang);
                return (
                  <div key={f.key}>
                    <dt className="text-xs text-muted">{lang === "gu" ? f.gu : f.en}</dt>
                    <dd className="text-sm">
                      {value}
                      {f.key === "date_of_birth" && raw && (
                        <div className="text-xs text-muted">
                          {lang === "gu" ? s.date_of_birth_words_gu : s.date_of_birth_words_en}
                        </div>
                      )}
                    </dd>
                  </div>
                );
              })}
            </dl>
          </Card>
        ))}
      </div>
      <IssueDialog
        key={issueKind ?? "none"}
        student={s}
        kind={issueKind}
        onClose={() => setIssueKind(null)}
        onIssued={(c) => {
          setIssueKind(null);
          refresh(c);
        }}
      />
      <DuplicateDialog
        cert={dupOf}
        onClose={() => setDupOf(null)}
        onDone={(c) => {
          setDupOf(null);
          refresh(c);
        }}
      />
      <Preview cert={preview} onClose={() => setPreview(null)} />
    </>
  );
}

export default function StudentViewPage() {
  return (
    <Suspense>
      <StudentProfile />
    </Suspense>
  );
}
