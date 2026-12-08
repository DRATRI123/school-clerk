"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowUpCircle, BookOpen, CalendarCheck, Plus } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { OfflineBanner, SyncBadge } from "@/components/offline";
import { SchoolPicker, useSchool } from "@/components/school-picker";
import { Badge, Button, Card, Empty, Input, PageHeader, Select, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { useI18n } from "@/lib/i18n";
import { localRows, matches, withFallback } from "@/lib/offline";
import { optLabel, STATUSES, type Student, studentName } from "@/lib/school-admin";
import { useSession } from "@/lib/session";

const PAGE = 50;

export default function StudentsPage() {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const router = useRouter();
  const school = useSchool();
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [standard, setStandard] = useState("");
  const [division, setDivision] = useState("");
  const [status, setStatus] = useState("studying");
  const [page, setPage] = useState(0);
  useEffect(() => {
    const id = setTimeout(() => {
      setDebounced(q);
      setPage(0);
    }, 250);
    return () => clearTimeout(id);
  }, [q]);

  const list = useQuery({
    queryKey: ["students", school.schoolId, debounced, standard, division, status, page],
    queryFn: () =>
      withFallback<{ total: number; items: Student[] }>(
        () =>
          api("/school/students", {
            query: {
              school_id: school.schoolId,
              q: debounced,
              standard,
              division,
              status,
              limit: PAGE,
              offset: page * PAGE,
            },
          }),
        async () => {
          // offline: the students of this school saved on the device, filtered the same way
          const rows = (await localRows<Student>("student"))
            .filter(
              (s) =>
                s.school_id === school.schoolId &&
                (!status || s.status === status) &&
                (!standard || String(s.current_standard ?? "") === standard) &&
                (!division || String(s.division ?? "").toLowerCase() === division.toLowerCase()) &&
                matches(s, debounced, ["name_en", "name_gu", "gr_number", "father_name_en", "father_name_gu"]),
            )
            .sort((a, b) => (Number(a.gr_number) || 0) - (Number(b.gr_number) || 0) || String(a.gr_number).localeCompare(String(b.gr_number)));
          return { total: rows.length, items: rows.slice(page * PAGE, (page + 1) * PAGE) };
        },
      ),
    enabled: !!school.schoolId,
    placeholderData: keepPreviousData,
  });
  const total = list.data?.data.total ?? 0;

  return (
    <>
      <PageHeader
        title={t("students")}
        sub={list.data ? `${t("total")}: ${total}` : undefined}
        actions={
          <>
            <SchoolPicker state={school} />
            <Link href="/students/gr/">
              <Button variant="secondary">
                <BookOpen size={16} /> {t("grRegister")}
              </Button>
            </Link>
            <Link href="/students/attendance/">
              <Button variant="secondary">
                <CalendarCheck size={16} /> {t("attendance")}
              </Button>
            </Link>
            {can("student.write") && (
              <Link href="/students/promotion/">
                <Button variant="secondary">
                  <ArrowUpCircle size={16} /> {t("promotion")}
                </Button>
              </Link>
            )}
            {can("student.write") && school.schoolId && (
              <Link href="/students/edit/">
                <Button>
                  <Plus size={16} /> {t("newStudent")}
                </Button>
              </Link>
            )}
          </>
        }
      />
      <OfflineBanner at={list.data?.offlineAt} />
      <Card>
        <div className="flex flex-wrap gap-3 border-b border-border p-4">
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder={t("studentSearch")}
            aria-label={t("search")}
            className="max-w-sm"
          />
          <Input
            value={standard}
            onChange={(e) => {
              setStandard(e.target.value);
              setPage(0);
            }}
            placeholder={t("standard")}
            aria-label={t("standard")}
            className="w-28"
          />
          <Input
            value={division}
            onChange={(e) => {
              setDivision(e.target.value);
              setPage(0);
            }}
            placeholder={t("division")}
            aria-label={t("division")}
            className="w-24"
          />
          <Select
            value={status}
            onChange={(e) => {
              setStatus(e.target.value);
              setPage(0);
            }}
            aria-label={t("status")}
            className="w-44"
          >
            <option value="">{t("allStatuses")}</option>
            {STATUSES.map((s) => (
              <option key={s.value} value={s.value}>
                {lang === "gu" ? s.gu : s.en}
              </option>
            ))}
          </Select>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-surface-2 text-left text-xs uppercase tracking-wide text-muted">
              <tr>
                <th className="px-4 py-2.5 font-medium">{t("grNo")}</th>
                <th className="px-4 py-2.5 font-medium">{lang === "gu" ? "નામ" : "Name"}</th>
                <th className="px-4 py-2.5 font-medium">{t("standard")}</th>
                <th className="px-4 py-2.5 font-medium">{t("rollNo")}</th>
                <th className="px-4 py-2.5 font-medium">{lang === "gu" ? "જન્મ તારીખ" : "Date of birth"}</th>
                <th className="px-4 py-2.5 font-medium">{t("status")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {(list.data?.data.items ?? []).map((s) => (
                <tr
                  key={s.id}
                  className="cursor-pointer hover:bg-surface-2"
                  onClick={() => router.push(`/students/view/?id=${s.id}`)}
                >
                  <td className="px-4 py-2.5 tabular">{s.gr_number}</td>
                  <td className="px-4 py-2.5">
                    <div className="font-medium">
                      {studentName(s, lang)} <SyncBadge row={s} />
                    </div>
                    <div className="text-xs text-muted">{lang === "gu" ? s.name_en : s.name_gu}</div>
                  </td>
                  <td className="px-4 py-2.5">{[s.current_standard, s.division].filter(Boolean).join(" ")}</td>
                  <td className="px-4 py-2.5 tabular">{s.roll_number ?? ""}</td>
                  <td className="px-4 py-2.5">{fmtDate(s.date_of_birth)}</td>
                  <td className="px-4 py-2.5">
                    <Badge tone={s.status === "studying" ? "success" : "neutral"}>
                      {optLabel(STATUSES, s.status, lang)}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {list.isLoading && (
            <Empty>
              <Spinner />
            </Empty>
          )}
          {!school.loading && !school.schoolId && <Empty>{t("noSchoolYet")}</Empty>}
          {list.data && total === 0 && <Empty>{t("noData")}</Empty>}
        </div>
        {total > PAGE && (
          <div className="flex items-center justify-end gap-2 border-t border-border p-3 text-sm">
            <span className="text-muted tabular">
              {page * PAGE + 1}–{Math.min(total, (page + 1) * PAGE)} / {total}
            </span>
            <Button size="sm" variant="secondary" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
              {t("previous")}
            </Button>
            <Button
              size="sm"
              variant="secondary"
              disabled={(page + 1) * PAGE >= total}
              onClick={() => setPage((p) => p + 1)}
            >
              {t("next")}
            </Button>
          </div>
        )}
      </Card>
    </>
  );
}
