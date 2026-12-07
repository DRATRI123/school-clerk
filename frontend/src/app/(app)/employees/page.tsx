"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { type ColumnDef, flexRender, getCoreRowModel, useReactTable } from "@tanstack/react-table";
import { Plus } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import { Button, Card, Empty, Input, PageHeader, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate, fmtMoney } from "@/lib/employee-fields";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

const PAGE = 25;

export default function EmployeesPage() {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const router = useRouter();
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [page, setPage] = useState(0);
  useEffect(() => {
    const id = setTimeout(() => {
      setDebounced(q);
      setPage(0);
    }, 250);
    return () => clearTimeout(id);
  }, [q]);

  const query = useQuery({
    queryKey: ["employees", debounced, page],
    queryFn: () => api("/data/employees", { query: { q: debounced, limit: PAGE, offset: page * PAGE } }),
    placeholderData: keepPreviousData,
  });

  const columns = useMemo<ColumnDef<any>[]>(
    () => [
      { header: lang === "gu" ? "કોડ" : "Code", accessorKey: "employee_code" },
      {
        header: lang === "gu" ? "નામ" : "Name",
        cell: ({ row }) => (
          <div>
            <div className="font-medium">{(lang === "gu" ? row.original.name_gu : row.original.name_en) || row.original.name_en}</div>
            <div className="text-xs text-muted">{lang === "gu" ? row.original.name_en : row.original.name_gu}</div>
          </div>
        ),
      },
      { header: lang === "gu" ? "હોદ્દો" : "Designation", accessorKey: "designation" },
      { header: lang === "gu" ? "જન્મ તારીખ" : "Date of birth", cell: ({ row }) => fmtDate(row.original.date_of_birth) },
      { header: lang === "gu" ? "નિવૃત્તિ" : "Retirement", cell: ({ row }) => fmtDate(row.original.retirement_date) },
      {
        header: lang === "gu" ? "મૂળ પગાર" : "Basic pay",
        cell: ({ row }) => <span className="tabular">{fmtMoney(row.original.basic_pay)}</span>,
      },
    ],
    [lang],
  );
  const table = useReactTable({ data: query.data?.items ?? [], columns, getCoreRowModel: getCoreRowModel() });
  const total = query.data?.total ?? 0;

  return (
    <>
      <PageHeader
        title={t("employees")}
        sub={query.data ? `${t("total")}: ${total}` : undefined}
        actions={
          can("employee.write") && (
            <Link href="/employees/edit/">
              <Button>
                <Plus size={16} /> {t("newEmployee")}
              </Button>
            </Link>
          )
        }
      />
      <Card>
        <div className="border-b border-border p-4">
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder={t("searchPlaceholder")}
            aria-label={t("search")}
            className="max-w-md"
          />
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-surface-2 text-left text-xs uppercase tracking-wide text-muted">
              {table.getHeaderGroups().map((hg) => (
                <tr key={hg.id}>
                  {hg.headers.map((h) => (
                    <th key={h.id} className="px-4 py-2.5 font-medium">
                      {flexRender(h.column.columnDef.header, h.getContext())}
                    </th>
                  ))}
                </tr>
              ))}
            </thead>
            <tbody className="divide-y divide-border">
              {table.getRowModel().rows.map((row) => (
                <tr
                  key={row.id}
                  className="cursor-pointer hover:bg-surface-2"
                  onClick={() => router.push(`/employees/view/?id=${row.original.id}`)}
                >
                  {row.getVisibleCells().map((c) => (
                    <td key={c.id} className="px-4 py-2.5">
                      {flexRender(c.column.columnDef.cell, c.getContext())}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          {query.isLoading && (
            <Empty>
              <Spinner />
            </Empty>
          )}
          {query.data && total === 0 && <Empty>{t("noData")}</Empty>}
        </div>
        {total > PAGE && (
          <div className="flex items-center justify-end gap-2 border-t border-border p-3 text-sm">
            <span className="text-muted tabular">
              {page * PAGE + 1}–{Math.min(total, (page + 1) * PAGE)} / {total}
            </span>
            <Button size="sm" variant="secondary" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
              {t("previous")}
            </Button>
            <Button size="sm" variant="secondary" disabled={(page + 1) * PAGE >= total} onClick={() => setPage((p) => p + 1)}>
              {t("next")}
            </Button>
          </div>
        )}
      </Card>
    </>
  );
}
