"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ClipboardCheck, Minus, Plus, Trash2 } from "lucide-react";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Badge, Button, Card, Dialog, Empty, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { pick, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

import { ExportButton, fmtAmount, FormDialog, THEAD, Td, Th } from "./common";

type Item = {
  id: string;
  name_en: string;
  name_gu?: string | null;
  category: "dead_stock" | "consumable";
  unit: string;
  received: string;
  issued: string;
  balance: string;
  remarks?: string | null;
};
type Entry = {
  id: string;
  kind: "receipt" | "issue";
  entry_date: string;
  quantity: string;
  voucher_number?: string | null;
  party?: string | null;
  remarks?: string | null;
  received: string | null;
  issued: string | null;
  balance: string;
};
type Verification = {
  id: string;
  academic_year: string;
  verified_on: string;
  book_balance: string;
  physical_quantity: string;
  difference: string;
  verified_by_name?: string | null;
  remarks?: string | null;
};
type Ledger = { item: Item; entries: Entry[]; verifications: Verification[] };

function ItemLedger({ itemId, onClose }: { itemId: string; onClose: () => void }) {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const qc = useQueryClient();
  const [form, setForm] = useState<"receipt" | "issue" | "verify" | null>(null);
  const q = useQuery({ queryKey: ["stock-ledger", itemId], queryFn: () => api<Ledger>(`/school/stock/items/${itemId}`) });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["stock-ledger", itemId] });
    qc.invalidateQueries({ queryKey: ["stock-items"] });
  };
  const remove = async (e: Entry) => {
    if (!confirm(`${t("delete")}?`)) return;
    try {
      await api(`/school/stock/entries/${e.id}`, { method: "DELETE" });
      refresh();
    } catch (err) {
      toast(errorText(err), "danger");
    }
  };
  const item = q.data?.item;
  return (
    <>
    <Dialog open onClose={onClose} title={item ? pick(item, "name", lang) : t("stockTab")} wide>
      {!q.data ? (
        <Spinner />
      ) : (
        <div className="flex flex-col gap-4">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="info">
              {t("balance")}: {fmtAmount(item!.balance)} {item!.unit}
            </Badge>
            <span className="flex-1" />
            {can("register.write") && (
              <>
                <Button size="sm" variant="secondary" onClick={() => setForm("receipt")}>
                  <Plus size={14} /> {t("receiptEntry")}
                </Button>
                <Button size="sm" variant="secondary" onClick={() => setForm("issue")}>
                  <Minus size={14} /> {t("issueEntry")}
                </Button>
                <Button size="sm" variant="secondary" onClick={() => setForm("verify")}>
                  <ClipboardCheck size={14} /> {t("physicalVerification")}
                </Button>
              </>
            )}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className={THEAD}>
                <tr>
                  <Th>{t("date")}</Th>
                  <Th>{t("voucherNo")}</Th>
                  <Th>{t("partyStock")}</Th>
                  <Th right>{t("receiptEntry")}</Th>
                  <Th right>{t("stockIssued")}</Th>
                  <Th right>{t("balance")}</Th>
                  <Th />
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {q.data.entries.map((e) => (
                  <tr key={e.id}>
                    <Td>{fmtDate(e.entry_date)}</Td>
                    <Td>{e.voucher_number}</Td>
                    <Td>{e.party}</Td>
                    <Td right>{fmtAmount(e.received)}</Td>
                    <Td right>{fmtAmount(e.issued)}</Td>
                    <Td right>{fmtAmount(e.balance)}</Td>
                    <Td right>
                      {can("register.write") && (
                        <Button size="sm" variant="ghost" onClick={() => remove(e)} aria-label={t("delete")}>
                          <Trash2 size={14} />
                        </Button>
                      )}
                    </Td>
                  </tr>
                ))}
              </tbody>
            </table>
            {q.data.entries.length === 0 && <Empty>{t("noData")}</Empty>}
          </div>
          {q.data.verifications.length > 0 && (
            <div>
              <h3 className="mb-2 text-sm font-semibold">{t("physicalVerification")}</h3>
              <table className="w-full text-sm">
                <thead className={THEAD}>
                  <tr>
                    <Th>{t("academicYear")}</Th>
                    <Th>{t("date")}</Th>
                    <Th right>{t("bookBalance")}</Th>
                    <Th right>{t("physicalQty")}</Th>
                    <Th right>{t("difference")}</Th>
                    <Th>{t("remarks")}</Th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {q.data.verifications.map((v) => (
                    <tr key={v.id}>
                      <Td>{v.academic_year}</Td>
                      <Td>{fmtDate(v.verified_on)}</Td>
                      <Td right>{fmtAmount(v.book_balance)}</Td>
                      <Td right>{fmtAmount(v.physical_quantity)}</Td>
                      <Td right className={v.difference.startsWith("-") ? "text-danger" : ""}>
                        {fmtAmount(v.difference)}
                      </Td>
                      <Td>
                        {v.remarks}
                        {v.verified_by_name && <div className="text-xs text-muted">{v.verified_by_name}</div>}
                      </Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </Dialog>
      {(form === "receipt" || form === "issue") && (
        <FormDialog
          title={form === "receipt" ? t("receiptEntry") : t("issueEntry")}
          onClose={() => setForm(null)}
          fields={[
            { key: "entry_date", label: t("date"), type: "date", required: true },
            { key: "quantity", label: `${t("quantity")} (${item?.unit ?? ""})`, type: "number", step: "0.001", required: true },
            { key: "voucher_number", label: t("voucherNo") },
            ...(form === "receipt" ? [{ key: "rate", label: t("rate"), type: "number" as const, step: "0.01" }] : []),
            { key: "party", label: t("partyStock"), wide: true },
            { key: "remarks", label: t("remarks"), type: "textarea" },
          ]}
          onSubmit={async (v) => {
            await api("/school/stock/entries", { method: "POST", body: { ...v, item_id: itemId, kind: form } });
            refresh();
          }}
        />
      )}
      {form === "verify" && (
        <FormDialog
          title={t("physicalVerification")}
          onClose={() => setForm(null)}
          fields={[
            { key: "verified_on", label: t("date"), type: "date", required: true },
            { key: "physical_quantity", label: t("physicalQty"), type: "number", step: "0.001", required: true },
            { key: "verified_by_name", label: t("verifiedBy"), wide: true },
            { key: "remarks", label: t("remarks"), type: "textarea" },
          ]}
          onSubmit={async (v) => {
            await api("/school/stock/verifications", { method: "POST", body: { ...v, item_id: itemId } });
            refresh();
          }}
        />
      )}
    </>
  );
}

export function StockRegister({ schoolId }: { schoolId: string }) {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const list = useQuery({
    queryKey: ["stock-items", schoolId],
    queryFn: () => api<Item[]>("/school/stock/items", { query: { school_id: schoolId } }),
  });
  const categories = [
    { value: "consumable", label: t("consumable") },
    { value: "dead_stock", label: t("deadStock") },
  ];
  const rows = list.data ?? [];
  return (
    <Card>
      <div className="flex flex-wrap gap-2 border-b border-border p-4">
        <span className="flex-1" />
        <ExportButton path="/school/stock/export" query={{ school_id: schoolId }} filename="stock-register.xlsx" />
        {can("register.write") && (
          <Button onClick={() => setAdding(true)}>
            <Plus size={16} /> {t("addItem")}
          </Button>
        )}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className={THEAD}>
            <tr>
              <Th>{t("stockTab")}</Th>
              <Th>{t("category")}</Th>
              <Th>{t("unit")}</Th>
              <Th right>{t("receiptEntry")}</Th>
              <Th right>{t("stockIssued")}</Th>
              <Th right>{t("balance")}</Th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map((r) => (
              <tr key={r.id} className="cursor-pointer hover:bg-surface-2" onClick={() => setOpen(r.id)}>
                <Td>{pick(r, "name", lang)}</Td>
                <Td>{r.category === "dead_stock" ? t("deadStock") : t("consumable")}</Td>
                <Td>{r.unit}</Td>
                <Td right>{fmtAmount(r.received)}</Td>
                <Td right>{fmtAmount(r.issued)}</Td>
                <Td right className="font-medium">
                  {fmtAmount(r.balance)}
                </Td>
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
      {adding && (
        <FormDialog
          title={t("addItem")}
          onClose={() => setAdding(false)}
          initial={{ category: "consumable" }}
          fields={[
            { key: "name_gu", label: t("titleGu") },
            { key: "name_en", label: t("titleEn"), required: true },
            { key: "category", label: t("category"), type: "select", options: categories, required: true },
            { key: "unit", label: t("unit"), required: true, hint: lang === "gu" ? "નંગ, બોક્સ, કિ.ગ્રા." : "nos, box, kg" },
            { key: "remarks", label: t("remarks"), type: "textarea" },
          ]}
          onSubmit={async (v) => {
            await api("/school/stock/items", { method: "POST", body: { ...v, id: crypto.randomUUID(), school_id: schoolId } });
            qc.invalidateQueries({ queryKey: ["stock-items"] });
          }}
        />
      )}
      {open && <ItemLedger itemId={open} onClose={() => setOpen(null)} />}
    </Card>
  );
}
