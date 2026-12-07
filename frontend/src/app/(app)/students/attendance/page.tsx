"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { SchoolPicker, useSchool } from "@/components/school-picker";
import { Alert, Button, Card, Empty, Field, Input, PageHeader, Spinner, Tabs, cn } from "@/components/ui";
import { api, download } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { studentName } from "@/lib/school-admin";
import { useSession } from "@/lib/session";

type Brief = { id: string; gr_number: string; roll_number: number | null; name_en: string; name_gu: string | null };
type Day = { id: string; version: number; marks: Record<string, "P" | "A">; holiday: boolean; note: string | null };
type Klass = { schoolId: string; standard: string; division: string };

function MarkGrid({ k, date }: { k: Klass; date: string }) {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const qc = useQueryClient();
  const key = ["attendance", k.schoolId, k.standard, k.division, date];
  const q = useQuery({
    queryKey: key,
    queryFn: () =>
      api<{ students: Brief[]; day: Day | null }>("/school/attendance", {
        query: { school_id: k.schoolId, on_date: date, standard: k.standard, division: k.division },
      }),
  });
  const [edits, setEdits] = useState<Record<string, "P" | "A">>({});
  const [holiday, setHoliday] = useState<boolean | null>(null);
  const day = q.data?.day;
  const isHoliday = holiday ?? day?.holiday ?? false;
  const mark = (id: string): "P" | "A" => edits[id] ?? day?.marks?.[id] ?? "P";
  const students = q.data?.students ?? [];
  const save = useMutation({
    mutationFn: () =>
      api<Day>("/school/attendance", {
        method: "PUT",
        body: {
          school_id: k.schoolId,
          on_date: date,
          standard: k.standard,
          division: k.division,
          holiday: isHoliday,
          marks: isHoliday ? {} : Object.fromEntries(students.map((s) => [s.id, mark(s.id)])),
          expected_version: day?.version,
        },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: key });
      qc.invalidateQueries({ queryKey: ["attendance-monthly"] });
      setEdits({});
      setHoliday(null);
      toast(t("saved"));
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  if (q.isLoading) return <Spinner />;
  if (q.isError) return <Alert tone="danger">{errorText(q.error)}</Alert>;
  const present = students.filter((s) => mark(s.id) === "P").length;
  const editable = can("attendance.write");
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-4 border-b border-border p-4 text-sm">
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={isHoliday} disabled={!editable} onChange={(e) => setHoliday(e.target.checked)} />
          {t("holiday")}
        </label>
        {!isHoliday && (
          <>
            <span className="tabular">
              {t("present")}: {present} · {t("absent")}: {students.length - present}
            </span>
            {editable && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setEdits(Object.fromEntries(students.map((s) => [s.id, "P" as const])))}
              >
                {t("allPresent")}
              </Button>
            )}
          </>
        )}
        {!day && <span className="text-muted">{t("notMarkedYet")}</span>}
      </div>
      {students.length === 0 ? (
        <Empty>{t("noStudentsInClass")}</Empty>
      ) : (
        !isHoliday && (
          <div className="grid gap-2 p-4 sm:grid-cols-2 lg:grid-cols-3">
            {students.map((s) => {
              const m = mark(s.id);
              return (
                <button
                  key={s.id}
                  type="button"
                  disabled={!editable}
                  onClick={() => setEdits((x) => ({ ...x, [s.id]: m === "P" ? "A" : "P" }))}
                  className={cn(
                    "flex items-center justify-between rounded-lg border px-3 py-2 text-left text-sm",
                    m === "P" ? "border-success/40 bg-success/10" : "border-danger/40 bg-danger/10",
                  )}
                  aria-pressed={m === "P"}
                >
                  <span>
                    <span className="mr-2 text-muted tabular">{s.roll_number ?? s.gr_number}</span>
                    {studentName(s, lang)}
                  </span>
                  <span className="font-semibold">{m === "P" ? (lang === "gu" ? "હા" : "P") : lang === "gu" ? "ગે" : "A"}</span>
                </button>
              );
            })}
          </div>
        )
      )}
      {editable && (
        <div className="border-t border-border p-4">
          <Button onClick={() => save.mutate()} disabled={save.isPending || (students.length === 0 && !isHoliday)}>
            {save.isPending ? t("saving") : t("save")}
          </Button>
        </div>
      )}
    </Card>
  );
}

type Monthly = {
  days_in_month: number;
  working_days: number[];
  holidays: number[];
  students: (Brief & { marks: Record<string, string>; present: number; absent: number })[];
  daily_present: Record<string, number>;
  total_present: number;
  total_absent: number;
};

function MonthlyRegister({ k, month }: { k: Klass; month: string }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const q = useQuery({
    queryKey: ["attendance-monthly", k.schoolId, k.standard, k.division, month],
    queryFn: () =>
      api<Monthly>("/school/attendance/monthly", {
        query: { school_id: k.schoolId, month, standard: k.standard, division: k.division },
      }),
  });
  const exp = useMutation({
    mutationFn: () =>
      download(
        `/school/attendance/monthly/export?${new URLSearchParams({ school_id: k.schoolId, month, standard: k.standard, division: k.division, lang })}`,
        undefined,
        `attendance-${month}.xlsx`,
      ),
    onError: (e) => toast(errorText(e), "danger"),
  });
  if (q.isLoading) return <Spinner />;
  if (q.isError) return <Alert tone="danger">{errorText(q.error)}</Alert>;
  const r = q.data!;
  const days = Array.from({ length: r.days_in_month }, (_, i) => i + 1);
  return (
    <Card>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border p-4 text-sm">
        <span className="tabular">
          {t("workingDays")}: {r.working_days.length} · {t("present")}: {r.total_present} · {t("absent")}: {r.total_absent}
        </span>
        <Button size="sm" variant="secondary" onClick={() => exp.mutate()} disabled={exp.isPending}>
          <Download size={14} /> Excel
        </Button>
      </div>
      <div className="overflow-x-auto">
        <table className="text-xs">
          <thead className="bg-surface-2 text-muted">
            <tr>
              <th className="sticky left-0 bg-surface-2 px-2 py-2 text-left">{lang === "gu" ? "નામ" : "Name"}</th>
              {days.map((d) => (
                <th key={d} className={cn("w-7 px-1 py-2 text-center", r.holidays.includes(d) && "text-warning")}>
                  {d}
                </th>
              ))}
              <th className="px-2 py-2">{t("present")}</th>
              <th className="px-2 py-2">{t("absent")}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {r.students.map((s) => (
              <tr key={s.id}>
                <td className="sticky left-0 whitespace-nowrap bg-surface px-2 py-1.5">
                  <span className="mr-1 text-muted tabular">{s.roll_number ?? s.gr_number}</span>
                  {studentName(s, lang)}
                </td>
                {days.map((d) => {
                  const m = s.marks[String(d)];
                  return (
                    <td key={d} className={cn("text-center", m === "A" && "font-semibold text-danger")}>
                      {r.holidays.includes(d) ? "—" : (m ?? "")}
                    </td>
                  );
                })}
                <td className="px-2 text-center tabular">{s.present}</td>
                <td className="px-2 text-center tabular">{s.absent}</td>
              </tr>
            ))}
            <tr className="bg-surface-2 font-medium">
              <td className="sticky left-0 bg-surface-2 px-2 py-1.5">{t("total")}</td>
              {days.map((d) => (
                <td key={d} className="text-center tabular">
                  {r.daily_present[String(d)] ?? ""}
                </td>
              ))}
              <td className="px-2 text-center tabular">{r.total_present}</td>
              <td className="px-2 text-center tabular">{r.total_absent}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </Card>
  );
}

export default function AttendancePage() {
  const { t } = useI18n();
  const school = useSchool();
  const today = new Date().toISOString().slice(0, 10);
  const [tab, setTab] = useState<"mark" | "month">("mark");
  const [date, setDate] = useState(today);
  const [month, setMonth] = useState(today.slice(0, 7));
  const [standard, setStandard] = useState("");
  const [division, setDivision] = useState("");
  const k: Klass | null = school.schoolId && standard ? { schoolId: school.schoolId, standard, division } : null;
  return (
    <>
      <PageHeader title={t("attendance")} actions={<SchoolPicker state={school} />} />
      <Tabs
        tabs={[
          { id: "mark", label: t("markAttendance") },
          { id: "month", label: t("monthlyRegister") },
        ]}
        value={tab}
        onChange={setTab}
      />
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <Field label={t("standard")}>
          <Input value={standard} onChange={(e) => setStandard(e.target.value)} className="w-28" />
        </Field>
        <Field label={t("division")}>
          <Input value={division} onChange={(e) => setDivision(e.target.value)} className="w-24" />
        </Field>
        {tab === "mark" ? (
          <Field label={t("date")}>
            <Input type="date" value={date} max={today} onChange={(e) => setDate(e.target.value)} className="w-44" />
          </Field>
        ) : (
          <Field label={t("month")}>
            <Input type="month" value={month} onChange={(e) => setMonth(e.target.value)} className="w-44" />
          </Field>
        )}
      </div>
      {!k ? (
        <Empty>{t("chooseClass")}</Empty>
      ) : tab === "mark" ? (
        <MarkGrid key={`${standard}|${division}|${date}`} k={k} date={date} />
      ) : (
        month && <MonthlyRegister k={k} month={month} />
      )}
    </>
  );
}
