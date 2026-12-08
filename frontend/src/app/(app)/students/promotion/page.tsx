"use client";

// Year-end promotion of one standard/division: preview every student with a result
// (promote, detain, left, passed out) and apply in one audited batch on the server.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUpCircle } from "lucide-react";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { SchoolPicker, useSchool } from "@/components/school-picker";
import { Alert, Badge, Button, Card, Empty, Field, Input, PageHeader, Select, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { studentName } from "@/lib/school-admin";
import { useSession } from "@/lib/session";

type Result = "promote" | "detain" | "left" | "passed";
type Row = {
  id: string;
  gr_number: string;
  roll_number: number | null;
  name_en: string;
  name_gu?: string | null;
  processed: boolean;
  from_enrolment: { result: string | null } | null;
  to_enrolment: { standard: string; division: string } | null;
};
type Preview = { suggested_to_standard: string | null; students: Row[] };

function yearLabel(start: number) {
  return `${start}-${String((start + 1) % 100).padStart(2, "0")}`;
}

function currentStart() {
  const d = new Date();
  return d.getMonth() >= 5 ? d.getFullYear() : d.getFullYear() - 1;
}

export default function PromotionPage() {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const qc = useQueryClient();
  const school = useSchool();
  const [start, setStart] = useState(currentStart());
  const [standard, setStandard] = useState("");
  const [division, setDivision] = useState("");
  const [toStandard, setToStandard] = useState<string | null>(null);
  const [toDivision, setToDivision] = useState<string | null>(null);
  const [results, setResults] = useState<Record<string, Result>>({});
  const fromYear = yearLabel(start);
  const toYear = yearLabel(start + 1);
  const preview = useQuery({
    queryKey: ["promotion", school.schoolId, fromYear, standard, division],
    queryFn: () =>
      api<Preview>("/school/promotion/preview", {
        query: { school_id: school.schoolId, from_year: fromYear, to_year: toYear, standard, division },
      }),
    enabled: !!school.schoolId && !!standard.trim(),
  });
  const pending = (preview.data?.students ?? []).filter((s) => !s.processed);
  const target = toStandard ?? preview.data?.suggested_to_standard ?? "";
  const targetDivision = toDivision ?? division;
  const resultOf = (id: string): Result => results[id] ?? "promote";
  const apply = useMutation({
    mutationFn: () =>
      api<{ counts: Record<string, number> }>("/school/promotion/apply", {
        method: "POST",
        body: {
          school_id: school.schoolId,
          from_year: fromYear,
          to_year: toYear,
          standard,
          division,
          to_standard: target || null,
          to_division: targetDivision,
          items: pending.map((s) => ({ student_id: s.id, result: resultOf(s.id) })),
        },
      }),
    onSuccess: (b) => {
      qc.invalidateQueries({ queryKey: ["promotion"] });
      qc.invalidateQueries({ queryKey: ["students"] });
      setResults({});
      toast(`${t("saved")}: ${Object.entries(b.counts).map(([k, n]) => `${k} ${n}`).join(", ")}`);
    },
  });
  const options: { value: Result; label: string }[] = [
    { value: "promote", label: t("promote") },
    { value: "detain", label: t("detain") },
    { value: "left", label: t("leftSchool") },
    { value: "passed", label: t("passedOut") },
  ];
  return (
    <>
      <PageHeader title={t("promotion")} sub={`${fromYear} → ${toYear}`} actions={<SchoolPicker state={school} />} />
      <Card className="mb-4">
        <div className="grid gap-4 p-4 sm:grid-cols-3 lg:grid-cols-6">
          <Field label={t("fromYear")}>
            <Select value={String(start)} onChange={(e) => setStart(Number(e.target.value))}>
              {[0, 1, 2, 3].map((n) => (
                <option key={n} value={currentStart() - n}>
                  {yearLabel(currentStart() - n)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t("standard")}>
            <Input value={standard} onChange={(e) => setStandard(e.target.value.trim())} />
          </Field>
          <Field label={t("division")}>
            <Input value={division} onChange={(e) => setDivision(e.target.value.trim())} />
          </Field>
          <Field label={t("toYear")}>
            <Input value={toYear} disabled />
          </Field>
          <Field label={t("toStandard")}>
            <Input value={target} onChange={(e) => setToStandard(e.target.value.trim())} />
          </Field>
          <Field label={t("toDivision")}>
            <Input value={targetDivision} onChange={(e) => setToDivision(e.target.value.trim())} />
          </Field>
        </div>
      </Card>
      {!standard ? (
        <Empty>{t("chooseClass")}</Empty>
      ) : preview.isLoading ? (
        <Spinner />
      ) : preview.isError ? (
        <Alert tone="danger">{errorText(preview.error)}</Alert>
      ) : (
        <Card>
          {apply.isError && (
            <div className="p-4">
              <Alert tone="danger">{errorText(apply.error)}</Alert>
            </div>
          )}
          <table className="w-full text-sm">
            <thead className="bg-surface-2 text-left text-xs uppercase tracking-wide text-muted">
              <tr>
                <th className="px-3 py-2.5">{lang === "gu" ? "ક્રમ" : "Roll"}</th>
                <th className="px-3 py-2.5">{t("grNo")}</th>
                <th className="px-3 py-2.5">{t("borrowerName")}</th>
                <th className="px-3 py-2.5">{t("result")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {(preview.data?.students ?? []).map((s) => (
                <tr key={s.id}>
                  <td className="px-3 py-2 tabular">{s.roll_number}</td>
                  <td className="px-3 py-2 tabular">{s.gr_number}</td>
                  <td className="px-3 py-2">{studentName(s as any, lang)}</td>
                  <td className="px-3 py-2">
                    {s.processed ? (
                      <Badge tone="success">
                        {t("alreadyProcessed")}: {s.from_enrolment?.result ?? ""}
                        {s.to_enrolment && ` → ${s.to_enrolment.standard} ${s.to_enrolment.division}`}
                      </Badge>
                    ) : (
                      <Select
                        value={resultOf(s.id)}
                        onChange={(e) => setResults((r) => ({ ...r, [s.id]: e.target.value as Result }))}
                        aria-label={t("result")}
                        className="max-w-56"
                      >
                        {options.map((o) => (
                          <option key={o.value} value={o.value}>
                            {o.label}
                          </option>
                        ))}
                      </Select>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {preview.data?.students.length === 0 && <Empty>{t("noStudentsInClass")}</Empty>}
          {can("student.write") && pending.length > 0 && (
            <div className="flex flex-wrap items-center gap-3 border-t border-border p-4">
              <span className="text-sm text-muted">
                {options.map((o) => `${o.label}: ${pending.filter((s) => resultOf(s.id) === o.value).length}`).join(" · ")}
              </span>
              <span className="flex-1" />
              <Button
                onClick={() => {
                  if (confirm(`${t("applyPromotion")} (${pending.length})?`)) apply.mutate();
                }}
                disabled={apply.isPending}
              >
                <ArrowUpCircle size={16} /> {t("applyPromotion")}
              </Button>
            </div>
          )}
        </Card>
      )}
    </>
  );
}
