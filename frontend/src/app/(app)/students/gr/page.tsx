"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { SchoolPicker, useSchool } from "@/components/school-picker";
import { Badge, Button, Card, CardHeader, Empty, Input, PageHeader, Spinner } from "@/components/ui";
import { api, download } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { useI18n } from "@/lib/i18n";
import { optLabel, STATUSES, type Student } from "@/lib/school-admin";
import { useSession } from "@/lib/session";

type Year = { id: string; label: string; start_date: string; end_date: string; is_current: boolean; version: number };

function AcademicYears({ schoolId }: { schoolId: string }) {
  const { t } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const qc = useQueryClient();
  const years = useQuery({
    queryKey: ["academic-years", schoolId],
    queryFn: () => api<Year[]>("/school/academic-years", { query: { school_id: schoolId } }),
  });
  const [label, setLabel] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const add = useMutation({
    mutationFn: () =>
      api("/school/academic-years", {
        method: "POST",
        body: { school_id: schoolId, label, start_date: start, end_date: end, is_current: true },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["academic-years", schoolId] });
      setLabel("");
      toast(t("saved"));
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  const makeCurrent = useMutation({
    mutationFn: (id: string) => api(`/school/academic-years/${id}`, { method: "PATCH", body: { is_current: true } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["academic-years", schoolId] }),
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <Card>
      <CardHeader title={t("academicYears")} sub={t("academicYearHint")} />
      <div className="flex flex-wrap gap-2 p-4">
        {(years.data ?? []).map((y) => (
          <button
            key={y.id}
            type="button"
            disabled={!can("school.write") || y.is_current}
            onClick={() => makeCurrent.mutate(y.id)}
            className="rounded-lg border border-border px-3 py-1.5 text-sm"
            title={`${fmtDate(y.start_date)} – ${fmtDate(y.end_date)}`}
          >
            {y.label} {y.is_current && <Badge tone="success">{t("current")}</Badge>}
          </button>
        ))}
      </div>
      {can("school.write") && (
        <form
          className="flex flex-wrap items-end gap-2 border-t border-border p-4"
          onSubmit={(e) => {
            e.preventDefault();
            add.mutate();
          }}
        >
          <Input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="2026-27" pattern="\d{4}-\d{2}" required className="w-28" aria-label={t("academicYear")} />
          <Input type="date" value={start} onChange={(e) => setStart(e.target.value)} required className="w-44" aria-label={t("fromDate")} />
          <Input type="date" value={end} onChange={(e) => setEnd(e.target.value)} required className="w-44" aria-label={t("toDate")} />
          <Button size="sm" type="submit" disabled={add.isPending}>
            {t("add")}
          </Button>
        </form>
      )}
    </Card>
  );
}

export default function GrRegisterPage() {
  const { t, lang } = useI18n();
  const router = useRouter();
  const toast = useToast();
  const school = useSchool();
  const reg = useQuery({
    queryKey: ["gr-register", school.schoolId],
    queryFn: () => api<{ rows: (Student & { lc_number?: string })[] }>("/school/gr-register", { query: { school_id: school.schoolId } }),
    enabled: !!school.schoolId,
  });
  const exp = useMutation({
    mutationFn: () =>
      download(`/school/gr-register/export?school_id=${school.schoolId}&lang=${lang}`, undefined, "general-register.xlsx"),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const rows = reg.data?.rows ?? [];
  return (
    <>
      <PageHeader
        title={t("grRegister")}
        sub={reg.data ? `${t("total")}: ${rows.length}` : undefined}
        actions={
          <>
            <SchoolPicker state={school} />
            <Button variant="secondary" onClick={() => exp.mutate()} disabled={!school.schoolId || exp.isPending}>
              <Download size={16} /> Excel
            </Button>
          </>
        }
      />
      <div className="flex flex-col gap-6">
        <Card>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="bg-surface-2 text-left text-xs uppercase tracking-wide text-muted">
                <tr>
                  <th className="px-3 py-2.5 font-medium">{t("grNo")}</th>
                  <th className="px-3 py-2.5 font-medium">{lang === "gu" ? "પ્રવેશ તારીખ" : "Admitted"}</th>
                  <th className="px-3 py-2.5 font-medium">{lang === "gu" ? "નામ" : "Name"}</th>
                  <th className="px-3 py-2.5 font-medium">{lang === "gu" ? "પિતાનું નામ" : "Father"}</th>
                  <th className="px-3 py-2.5 font-medium">{lang === "gu" ? "જન્મ તારીખ" : "Date of birth"}</th>
                  <th className="px-3 py-2.5 font-medium">{lang === "gu" ? "પ્રવેશ ધો." : "Adm. std."}</th>
                  <th className="px-3 py-2.5 font-medium">{t("standard")}</th>
                  <th className="px-3 py-2.5 font-medium">{t("status")}</th>
                  <th className="px-3 py-2.5 font-medium">{lang === "gu" ? "એલ.સી." : "LC"}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {rows.map((s) => (
                  <tr key={s.id} className="cursor-pointer hover:bg-surface-2" onClick={() => router.push(`/students/view/?id=${s.id}`)}>
                    <td className="px-3 py-2 tabular">{s.gr_number}</td>
                    <td className="px-3 py-2">{fmtDate(s.admission_date)}</td>
                    <td className="px-3 py-2">
                      <div>{s.name_gu || s.name_en}</div>
                      <div className="text-xs text-muted">{s.name_gu ? s.name_en : ""}</div>
                    </td>
                    <td className="px-3 py-2">{s.father_name}</td>
                    <td className="px-3 py-2">
                      {fmtDate(s.date_of_birth)}
                      <div className="text-xs text-muted">{lang === "gu" ? s.date_of_birth_words_gu : s.date_of_birth_words_en}</div>
                    </td>
                    <td className="px-3 py-2">{s.admission_standard}</td>
                    <td className="px-3 py-2">{[s.current_standard, s.division].filter(Boolean).join(" ")}</td>
                    <td className="px-3 py-2">{optLabel(STATUSES, s.status, lang)}</td>
                    <td className="px-3 py-2 tabular">{s.lc_number}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {reg.isLoading && (
              <Empty>
                <Spinner />
              </Empty>
            )}
            {reg.data && rows.length === 0 && <Empty>{t("noData")}</Empty>}
          </div>
        </Card>
        {school.schoolId && <AcademicYears schoolId={school.schoolId} />}
      </div>
    </>
  );
}
