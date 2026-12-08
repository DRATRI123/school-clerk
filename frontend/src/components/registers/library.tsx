"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BookPlus, Plus, Undo2 } from "lucide-react";
import { useState } from "react";

import { Badge, Button, Card, Empty, Input, Spinner, Tabs } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { pick, useI18n } from "@/lib/i18n";
import type { Student } from "@/lib/school-admin";
import { useSession } from "@/lib/session";

import { ExportButton, fmtAmount, FormDialog, THEAD, Td, Th, today } from "./common";

type Book = {
  id: string;
  version: number;
  accession_number: string;
  accession_date?: string | null;
  title_en?: string | null;
  title_gu?: string | null;
  author?: string | null;
  publisher?: string | null;
  publication_year?: number | null;
  price?: string | null;
  isbn?: string | null;
  status: "available" | "issued" | "lost" | "withdrawn";
};
type Loan = {
  id: string;
  book_id: string;
  accession_number?: string;
  title_en?: string | null;
  title_gu?: string | null;
  borrower_type: "student" | "staff";
  borrower_name: string;
  issue_date: string;
  due_date: string;
  return_date?: string | null;
  days_overdue: number;
  overdue: boolean;
};

const BOOK_FIELDS = ["accession_number", "accession_date", "title_gu", "title_en", "author", "publisher", "publication_year", "price", "isbn"];

function plusDays(days: number) {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

export function LibraryRegister({ schoolId }: { schoolId: string }) {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const qc = useQueryClient();
  const [view, setView] = useState<"books" | "out" | "overdue">("books");
  const [q, setQ] = useState("");
  const [bookForm, setBookForm] = useState<{ book: Book | null } | null>(null);
  const [issueOf, setIssueOf] = useState<Book | null>(null);
  const [returnOf, setReturnOf] = useState<Loan | null>(null);
  const books = useQuery({
    queryKey: ["library-books", schoolId, q],
    queryFn: () => api<Book[]>("/school/library/books", { query: { school_id: schoolId, q } }),
    enabled: view === "books",
  });
  const loans = useQuery({
    queryKey: ["library-loans", schoolId, view],
    queryFn: async () =>
      view === "overdue"
        ? (await api<{ items: Loan[] }>("/school/library/overdue", { query: { school_id: schoolId } })).items
        : api<Loan[]>("/school/library/loans", { query: { school_id: schoolId, open_only: true } }),
    enabled: view !== "books",
  });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["library-books"] });
    qc.invalidateQueries({ queryKey: ["library-loans"] });
  };
  const statusBadge = (s: Book["status"]) =>
    s === "available" ? <Badge tone="success">{t("available")}</Badge> : <Badge tone="warning">{s === "issued" ? t("issuedOut") : s}</Badge>;
  const writable = can("register.write");
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2 border-b border-border p-4">
        <Tabs
          tabs={[
            { id: "books", label: t("accessionNo") },
            { id: "out", label: t("onlyOpen") },
            { id: "overdue", label: t("overdue") },
          ]}
          value={view}
          onChange={setView}
        />
        <span className="flex-1" />
        <ExportButton path="/school/library/export" query={{ school_id: schoolId }} filename="accession-register.xlsx" />
        {writable && (
          <Button onClick={() => setBookForm({ book: null })}>
            <Plus size={16} /> {t("addBook")}
          </Button>
        )}
      </div>
      {view === "books" ? (
        <div className="overflow-x-auto">
          <div className="p-4 pb-0">
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("search")} className="max-w-sm" aria-label={t("search")} />
          </div>
          <table className="mt-3 w-full text-sm">
            <thead className={THEAD}>
              <tr>
                <Th>{t("accessionNo")}</Th>
                <Th>{t("bookTitle")}</Th>
                <Th>{t("author")}</Th>
                <Th>{t("publisher")}</Th>
                <Th right>{t("price")}</Th>
                <Th>{t("status")}</Th>
                <Th />
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {(books.data ?? []).map((b) => (
                <tr key={b.id}>
                  <Td className="tabular">{b.accession_number}</Td>
                  <Td>
                    <button className="text-left hover:underline" onClick={() => writable && setBookForm({ book: b })}>
                      {pick(b, "title", lang)}
                    </button>
                  </Td>
                  <Td>{b.author}</Td>
                  <Td>
                    {b.publisher}
                    {b.publication_year && <span className="text-xs text-muted"> ({b.publication_year})</span>}
                  </Td>
                  <Td right>{fmtAmount(b.price)}</Td>
                  <Td>{statusBadge(b.status)}</Td>
                  <Td right>
                    {writable && b.status === "available" && (
                      <Button size="sm" variant="ghost" onClick={() => setIssueOf(b)}>
                        <BookPlus size={14} /> {t("issueBook")}
                      </Button>
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </table>
          {books.isLoading && (
            <Empty>
              <Spinner />
            </Empty>
          )}
          {books.data && books.data.length === 0 && <Empty>{t("noData")}</Empty>}
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className={THEAD}>
              <tr>
                <Th>{t("accessionNo")}</Th>
                <Th>{t("bookTitle")}</Th>
                <Th>{t("borrower")}</Th>
                <Th>{t("issueDate")}</Th>
                <Th>{t("dueDate")}</Th>
                <Th right>{t("daysOverdue")}</Th>
                <Th />
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {(loans.data ?? []).map((l) => (
                <tr key={l.id}>
                  <Td className="tabular">{l.accession_number}</Td>
                  <Td>{pick(l, "title", lang)}</Td>
                  <Td>
                    {l.borrower_name}
                    <div className="text-xs text-muted">{l.borrower_type === "student" ? t("borrowerStudent") : t("borrowerStaff")}</div>
                  </Td>
                  <Td>{fmtDate(l.issue_date)}</Td>
                  <Td>{fmtDate(l.due_date)}</Td>
                  <Td right className={l.overdue ? "text-danger" : ""}>
                    {l.days_overdue || ""}
                  </Td>
                  <Td right>
                    {writable && (
                      <Button size="sm" variant="ghost" onClick={() => setReturnOf(l)}>
                        <Undo2 size={14} /> {t("returnBook")}
                      </Button>
                    )}
                  </Td>
                </tr>
              ))}
            </tbody>
          </table>
          {loans.isLoading && (
            <Empty>
              <Spinner />
            </Empty>
          )}
          {loans.data && loans.data.length === 0 && <Empty>{t("noData")}</Empty>}
        </div>
      )}
      {bookForm && (
        <FormDialog
          title={bookForm.book ? `${t("edit")}: ${bookForm.book.accession_number}` : t("addBook")}
          onClose={() => setBookForm(null)}
          initial={
            bookForm.book
              ? Object.fromEntries(BOOK_FIELDS.map((k) => [k, String((bookForm.book as any)[k] ?? "")]))
              : { accession_date: today() }
          }
          fields={[
            { key: "accession_number", label: t("accessionNo"), required: true },
            { key: "accession_date", label: t("date"), type: "date" },
            { key: "title_gu", label: t("titleGu"), wide: true },
            { key: "title_en", label: t("titleEn"), wide: true },
            { key: "author", label: t("author") },
            { key: "publisher", label: t("publisher") },
            { key: "publication_year", label: t("pubYear"), type: "number" },
            { key: "price", label: t("price"), type: "number", step: "0.01" },
            { key: "isbn", label: t("isbn") },
          ]}
          onSubmit={async (v) => {
            if (bookForm.book) {
              await api(`/school/library/books/${bookForm.book.id}`, {
                method: "PATCH",
                body: { ...v, expected_version: bookForm.book.version },
              });
            } else {
              await api("/school/library/books", { method: "POST", body: { ...v, id: crypto.randomUUID(), school_id: schoolId } });
            }
            refresh();
          }}
        />
      )}
      {issueOf && (
        <FormDialog
          title={`${t("issueBook")}: ${issueOf.accession_number} ${pick(issueOf, "title", lang)}`}
          onClose={() => setIssueOf(null)}
          initial={{ borrower_type: "student", issue_date: today(), due_date: plusDays(14) }}
          fields={[
            {
              key: "borrower_type",
              label: t("borrower"),
              type: "select",
              options: [
                { value: "student", label: t("borrowerStudent") },
                { value: "staff", label: t("borrowerStaff") },
              ],
              required: true,
            },
            { key: "gr_number", label: t("studentGrNo"), hint: lang === "gu" ? "વિદ્યાર્થી માટે" : "For a student" },
            { key: "borrower_name", label: t("borrowerName"), wide: true, hint: lang === "gu" ? "કર્મચારી માટે" : "For staff" },
            { key: "issue_date", label: t("issueDate"), type: "date", required: true },
            { key: "due_date", label: t("dueDate"), type: "date", required: true },
          ]}
          onSubmit={async (v) => {
            let student_id: string | null = null;
            if (v.borrower_type === "student") {
              const found = await api<{ items: Student[] }>("/school/students", {
                query: { school_id: schoolId, q: v.gr_number ?? "", status: "studying" },
              });
              const s = found.items.find((x) => x.gr_number === (v.gr_number ?? "").trim());
              if (!s) throw new Error(lang === "gu" ? "આ જી.આર. નંબરનો વિદ્યાર્થી મળ્યો નહીં" : "No studying student with this G.R. number");
              student_id = s.id;
            }
            const { gr_number: _gr, ...rest } = v;
            void _gr;
            await api("/school/library/loans", { method: "POST", body: { ...rest, book_id: issueOf.id, student_id } });
            refresh();
          }}
        />
      )}
      {returnOf && (
        <FormDialog
          title={`${t("returnBook")}: ${returnOf.accession_number}`}
          onClose={() => setReturnOf(null)}
          initial={{ return_date: today() }}
          fields={[
            { key: "return_date", label: t("returnDate"), type: "date", required: true },
            { key: "remarks", label: t("remarks"), type: "textarea" },
          ]}
          onSubmit={async (v) => {
            await api(`/school/library/loans/${returnOf.id}/return`, { method: "POST", body: v });
            refresh();
          }}
        />
      )}
    </Card>
  );
}
