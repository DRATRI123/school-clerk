"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Plus } from "lucide-react";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { SchoolPicker, useSchool } from "@/components/school-picker";
import { Alert, Button, Card, Dialog, Empty, Field, Input, PageHeader, Spinner, Tabs, Textarea } from "@/components/ui";
import { api, download } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

type Direction = "inward" | "outward";
type Entry = {
  id: string;
  version: number;
  direction: Direction;
  serial_number: number;
  register_year: number;
  entry_date: string;
  party: string;
  subject: string;
  reference_number: string | null;
  reference_date: string | null;
  file_number: string | null;
  mode: string | null;
  remarks: string | null;
};

const FIELDS = ["entry_date", "party", "subject", "reference_number", "reference_date", "file_number", "mode", "remarks"] as const;

function EntryDialog({
  open,
  direction,
  schoolId,
  entry,
  onClose,
}: {
  open: boolean;
  direction: Direction;
  schoolId: string;
  entry: Entry | null;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const [v, setV] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      FIELDS.map((f) => [f, entry ? String(entry[f] ?? "") : f === "entry_date" ? new Date().toISOString().slice(0, 10) : ""]),
    ),
  );
  const set = (k: string) => (e: { target: { value: string } }) => setV((x) => ({ ...x, [k]: e.target.value }));
  const save = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = {};
      for (const f of FIELDS) body[f] = v[f] === "" ? null : v[f];
      if (entry) {
        delete body.entry_date;
        return api(`/school/correspondence/${entry.id}`, {
          method: "PATCH",
          body: { ...body, expected_version: entry.version },
        });
      }
      return api("/school/correspondence", {
        method: "POST",
        body: { ...body, id: crypto.randomUUID(), school_id: schoolId, direction },
      });
    },
    onSuccess: (e: any) => {
      qc.invalidateQueries({ queryKey: ["correspondence"] });
      toast(`${t("saved")}: ${e.serial_number}/${e.register_year}`);
      onClose();
    },
  });
  return (
    <Dialog open={open} onClose={onClose} title={direction === "inward" ? t("inwardEntry") : t("outwardEntry")}>
      <form
        className="grid gap-4 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        {save.isError && (
          <div className="sm:col-span-2">
            <Alert tone="danger">{errorText(save.error)}</Alert>
          </div>
        )}
        <Field label={t("date")}>
          <Input type="date" value={v.entry_date} onChange={set("entry_date")} disabled={!!entry} required />
        </Field>
        <Field label={direction === "inward" ? t("receivedFrom") : t("sentTo")}>
          <Input value={v.party} onChange={set("party")} required />
        </Field>
        <Field label={t("subject")} className="sm:col-span-2">
          <Textarea rows={2} value={v.subject} onChange={set("subject")} required />
        </Field>
        <Field label={t("referenceNo")}>
          <Input value={v.reference_number} onChange={set("reference_number")} />
        </Field>
        <Field label={t("referenceDate")}>
          <Input type="date" value={v.reference_date} onChange={set("reference_date")} />
        </Field>
        <Field label={t("fileNo")}>
          <Input value={v.file_number} onChange={set("file_number")} />
        </Field>
        <Field label={t("mode")}>
          <Input value={v.mode} onChange={set("mode")} placeholder={t("modeHint")} />
        </Field>
        <Field label={t("remarks")} className="sm:col-span-2">
          <Textarea rows={2} value={v.remarks} onChange={set("remarks")} />
        </Field>
        <div className="sm:col-span-2">
          <Button type="submit" disabled={save.isPending}>
            {save.isPending ? t("saving") : t("save")}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

export default function RegistersPage() {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const school = useSchool();
  const [direction, setDirection] = useState<Direction>("inward");
  const [year, setYear] = useState(new Date().getFullYear());
  const [q, setQ] = useState("");
  const [dialog, setDialog] = useState<{ entry: Entry | null } | null>(null);
  const list = useQuery({
    queryKey: ["correspondence", school.schoolId, direction, year, q],
    queryFn: () =>
      api<Entry[]>("/school/correspondence", { query: { school_id: school.schoolId, direction, year, q } }),
    enabled: !!school.schoolId,
  });
  const exp = useMutation({
    mutationFn: () =>
      download(
        `/school/correspondence/export?${new URLSearchParams({ school_id: school.schoolId!, direction, year: String(year), lang })}`,
        undefined,
        `${direction}-register-${year}.xlsx`,
      ),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const rows = list.data ?? [];
  return (
    <>
      <PageHeader
        title={t("inwardOutward")}
        actions={
          <>
            <SchoolPicker state={school} />
            <Button variant="secondary" onClick={() => exp.mutate()} disabled={!school.schoolId || exp.isPending}>
              <Download size={16} /> Excel
            </Button>
            {can("register.write") && school.schoolId && (
              <Button onClick={() => setDialog({ entry: null })}>
                <Plus size={16} /> {t("add")}
              </Button>
            )}
          </>
        }
      />
      <Tabs
        tabs={[
          { id: "inward", label: t("inward") },
          { id: "outward", label: t("outward") },
        ]}
        value={direction}
        onChange={setDirection}
      />
      <Card>
        <div className="flex flex-wrap gap-3 border-b border-border p-4">
          <Input
            type="number"
            value={year}
            onChange={(e) => setYear(Number(e.target.value) || new Date().getFullYear())}
            className="w-28"
            aria-label={t("year")}
          />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("search")} className="max-w-sm" aria-label={t("search")} />
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-surface-2 text-left text-xs uppercase tracking-wide text-muted">
              <tr>
                <th className="px-3 py-2.5">{lang === "gu" ? "ક્રમ" : "No."}</th>
                <th className="px-3 py-2.5">{t("date")}</th>
                <th className="px-3 py-2.5">{direction === "inward" ? t("receivedFrom") : t("sentTo")}</th>
                <th className="px-3 py-2.5">{t("subject")}</th>
                <th className="px-3 py-2.5">{t("referenceNo")}</th>
                <th className="px-3 py-2.5">{t("fileNo")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {rows.map((r) => (
                <tr
                  key={r.id}
                  className={can("register.write") ? "cursor-pointer hover:bg-surface-2" : ""}
                  onClick={() => can("register.write") && setDialog({ entry: r })}
                >
                  <td className="px-3 py-2 tabular">{r.serial_number}</td>
                  <td className="px-3 py-2">{fmtDate(r.entry_date)}</td>
                  <td className="px-3 py-2">{r.party}</td>
                  <td className="px-3 py-2">{r.subject}</td>
                  <td className="px-3 py-2">
                    {r.reference_number}
                    {r.reference_date && <div className="text-xs text-muted">{fmtDate(r.reference_date)}</div>}
                  </td>
                  <td className="px-3 py-2">{r.file_number}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {list.isLoading && (
            <Empty>
              <Spinner />
            </Empty>
          )}
          {list.data && rows.length === 0 && <Empty>{t("noData")}</Empty>}
        </div>
      </Card>
      {dialog && school.schoolId && (
        <EntryDialog
          key={dialog.entry?.id ?? "new"}
          open
          direction={direction}
          schoolId={school.schoolId}
          entry={dialog.entry}
          onClose={() => setDialog(null)}
        />
      )}
    </>
  );
}
