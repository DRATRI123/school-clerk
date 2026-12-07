"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, FileSpreadsheet, Upload } from "lucide-react";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, CardHeader, Empty, Field, Input, PageHeader, Select, Spinner } from "@/components/ui";
import { api, download } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { pick, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

type Tpl = { id: string; name_en: string; name_gu: string | null; kind: string; entity: string | null; version: number };
type Gen = { id: string; title: string; format: string; sha256: string; document_number: string | null; created_at: string };

const EXPORT_COLUMNS = [
  "employee.employee_code",
  "employee.name_gu",
  "employee.name_en",
  "employee.designation",
  "employee.date_of_birth",
  "employee.appointment_date",
  "employee.retirement_date",
  "employee.basic_pay",
];

export default function DocumentsPage() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const { can } = useSession();

  const templates = useQuery<{ items: Tpl[] }>({ queryKey: ["templates"], queryFn: () => api("/data/document-templates", { query: { limit: 200 } }) });
  const generated = useQuery<Gen[]>({ queryKey: ["generated"], queryFn: () => api("/documents/generated") });
  const employees = useQuery({ queryKey: ["employees-pick"], queryFn: () => api("/data/employees", { query: { limit: 100 } }) });

  // upload
  const [file, setFile] = useState<File | null>(null);
  const [nameGu, setNameGu] = useState("");
  const [nameEn, setNameEn] = useState("");
  const [placeholders, setPlaceholders] = useState<{ path: string; known: boolean }[] | null>(null);
  const upload = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.append("file", file!);
      form.append("name_en", nameEn || file!.name.replace(/\.docx$/i, ""));
      if (nameGu) form.append("name_gu", nameGu);
      return api("/documents/templates/docx", { method: "POST", form });
    },
    onSuccess: (r) => {
      setPlaceholders(r.placeholders);
      setFile(null);
      setNameEn("");
      setNameGu("");
      qc.invalidateQueries({ queryKey: ["templates"] });
      toast(t("saved"));
    },
    onError: (e) => toast(errorText(e), "danger"),
  });

  // generate
  const [tplId, setTplId] = useState("");
  const [empId, setEmpId] = useState("");
  const [docNo, setDocNo] = useState("");
  const [missing, setMissing] = useState<string[] | null>(null);
  const tpl = templates.data?.items.find((x) => x.id === tplId);
  const generate = useMutation({
    mutationFn: () =>
      api("/documents/generate", {
        method: "POST",
        body: {
          template_id: tplId,
          format: tpl?.kind === "html" ? "pdf" : "docx",
          employee_id: empId || undefined,
          document_number: docNo || undefined,
        },
      }),
    onSuccess: async (r) => {
      setMissing(r.missing_fields ?? []);
      qc.invalidateQueries({ queryKey: ["generated"] });
      await download(`/documents/generated/${r.id}/download`, undefined, `${tpl?.name_en ?? "document"}.${tpl?.kind === "html" ? "pdf" : "docx"}`);
    },
    onError: (e) => toast(errorText(e), "danger"),
  });

  const exportXlsx = useMutation({
    mutationFn: () => download("/documents/export/xlsx", { entity: "employee", columns: EXPORT_COLUMNS, lang, totals: ["employee.basic_pay"] }, "employees.xlsx"),
    onError: (e) => toast(errorText(e), "danger"),
  });

  return (
    <>
      <PageHeader
        title={t("documents")}
        actions={
          <Button variant="secondary" onClick={() => exportXlsx.mutate()} disabled={exportXlsx.isPending}>
            {exportXlsx.isPending ? <Spinner /> : <FileSpreadsheet size={16} />} {t("exportExcel")}
          </Button>
        }
      />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader title={t("generate")} />
          <div className="flex flex-col gap-4 p-5">
            <Field label={t("templates")}>
              <Select value={tplId} onChange={(e) => setTplId(e.target.value)} data-testid="template-select">
                <option value="">—</option>
                {(templates.data?.items ?? []).map((x) => (
                  <option key={x.id} value={x.id}>
                    {pick(x, "name", lang)} ({x.kind})
                  </option>
                ))}
              </Select>
            </Field>
            <Field label={t("employee")}>
              <Select value={empId} onChange={(e) => setEmpId(e.target.value)}>
                <option value="">—</option>
                {(employees.data?.items ?? []).map((e: { id: string; name_gu?: string; name_en?: string; employee_code?: string }) => (
                  <option key={e.id} value={e.id}>
                    {(lang === "gu" ? e.name_gu || e.name_en : e.name_en || e.name_gu) ?? ""} {e.employee_code && `(${e.employee_code})`}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label={t("documentNumber")}>
              <Input value={docNo} onChange={(e) => setDocNo(e.target.value)} />
            </Field>
            <Button onClick={() => generate.mutate()} disabled={!tplId || generate.isPending} data-testid="generate">
              {generate.isPending ? <Spinner /> : <Download size={16} />} {t("generate")}
            </Button>
            {missing && missing.length > 0 && (
              <Alert tone="warning">
                {t("missingFields")}: {missing.map((m) => <code key={m} className="mr-2">{m}</code>)}
              </Alert>
            )}
            <p className="text-xs text-muted">{t("previewNotice")}</p>
          </div>
        </Card>

        {can("document.template") && (
          <Card>
            <CardHeader title={t("uploadTemplate")} sub="{{employee.name_gu}} · {{employee.date_of_birth|date}} · {{today|date}}" />
            <div className="flex flex-col gap-4 p-5">
              <Input type="file" accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
              <div className="grid grid-cols-2 gap-3">
                <Field label="નામ (ગુજરાતી)">
                  <Input value={nameGu} onChange={(e) => setNameGu(e.target.value)} />
                </Field>
                <Field label="Name (English)">
                  <Input value={nameEn} onChange={(e) => setNameEn(e.target.value)} />
                </Field>
              </div>
              <Button onClick={() => upload.mutate()} disabled={!file || upload.isPending}>
                {upload.isPending ? <Spinner /> : <Upload size={16} />} {t("uploadTemplate")}
              </Button>
              {placeholders && (
                <div>
                  <div className="mb-1 text-sm font-medium">{t("placeholders")}</div>
                  <div className="flex flex-wrap gap-1">
                    {placeholders.map((p) => (
                      <Badge key={p.path} tone={p.known ? "success" : "danger"}>
                        {p.path}
                      </Badge>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </Card>
        )}
      </div>

      <Card className="mt-6">
        <CardHeader title={t("generated")} />
        {!generated.data?.length ? (
          <Empty>{generated.isLoading ? <Spinner /> : t("noData")}</Empty>
        ) : (
          <table className="w-full text-sm">
            <tbody>
              {generated.data.map((d) => (
                <tr key={d.id} className="border-t border-border first:border-0">
                  <td className="px-5 py-2">{d.title}</td>
                  <td className="px-2">{d.document_number}</td>
                  <td className="px-2">
                    <Badge>{d.format}</Badge>
                  </td>
                  <td className="px-2 font-mono text-xs text-muted" title={`SHA-256 ${d.sha256}`}>
                    {d.sha256.slice(0, 12)}…
                  </td>
                  <td className="px-2 tabular">{fmtDate(d.created_at)}</td>
                  <td className="px-5 text-right">
                    <Button size="sm" variant="ghost" onClick={() => download(`/documents/generated/${d.id}/download`, undefined, `${d.title}.${d.format}`)}>
                      <Download size={14} /> {t("download")}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}
