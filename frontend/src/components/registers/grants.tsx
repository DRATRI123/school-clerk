"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useState } from "react";

import { Alert, Badge, Button, Card, Dialog, Empty, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

import { ExportButton, fmtAmount, FormDialog, THEAD, Td, Th } from "./common";

type Grant = {
  id: string;
  version: number;
  scheme: string;
  financial_year?: string | null;
  sanction_order_number: string;
  sanction_date: string;
  received_date?: string | null;
  amount: string;
  spent: string;
  balance: string;
  overspent: boolean;
  purpose?: string | null;
};
type Expense = {
  id: string;
  expense_date: string;
  voucher_number: string;
  particulars: string;
  payee?: string | null;
  amount: string;
  cumulative: string;
  over_grant: boolean;
  override_reason?: string | null;
};
type Utilisation = { grant: Grant; expenses: Expense[]; notice_en: string; notice_gu: string };

function GrantDetail({ grantId, onClose }: { grantId: string; onClose: () => void }) {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const q = useQuery({ queryKey: ["grant", grantId], queryFn: () => api<Utilisation>(`/school/grants/${grantId}`) });
  const g = q.data?.grant;
  return (
    <>
      <Dialog open onClose={onClose} title={g ? `${g.scheme} — ${t("utilisation")}` : t("grantsTab")} wide>
        {!q.data ? (
          <Spinner />
        ) : (
          <div className="flex flex-col gap-4">
            <Alert tone="warning">{lang === "gu" ? q.data.notice_gu : q.data.notice_en}</Alert>
            <dl className="grid gap-3 text-sm sm:grid-cols-3">
              <div>
                <dt className="text-xs text-muted">{t("sanctionOrderNo")}</dt>
                <dd>
                  {g!.sanction_order_number} · {fmtDate(g!.sanction_date)}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-muted">{t("grantAmount")}</dt>
                <dd className="tabular">₹ {fmtAmount(g!.amount)}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted">{t("spent")}</dt>
                <dd className="tabular">₹ {fmtAmount(g!.spent)}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted">{t("balance")}</dt>
                <dd className={`tabular font-semibold ${g!.overspent ? "text-danger" : ""}`}>₹ {fmtAmount(g!.balance)}</dd>
              </div>
            </dl>
            <div className="flex gap-2">
              <span className="flex-1" />
              <ExportButton path={`/school/grants/${grantId}/export`} query={{}} filename="grant-utilisation.xlsx" />
              {can("register.write") && (
                <Button onClick={() => setAdding(true)}>
                  <Plus size={16} /> {t("addExpense")}
                </Button>
              )}
            </div>
            <table className="w-full text-sm">
              <thead className={THEAD}>
                <tr>
                  <Th>{t("date")}</Th>
                  <Th>{t("voucherNo")}</Th>
                  <Th>{t("particulars")}</Th>
                  <Th right>{t("spent")}</Th>
                  <Th right>{t("total")}</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {q.data.expenses.map((e) => (
                  <tr key={e.id}>
                    <Td>{fmtDate(e.expense_date)}</Td>
                    <Td>{e.voucher_number}</Td>
                    <Td>
                      {e.particulars}
                      {e.payee && <div className="text-xs text-muted">{e.payee}</div>}
                      {e.over_grant && (
                        <div className="text-xs">
                          <Badge tone="danger">{t("overGrant")}</Badge> {e.override_reason}
                        </div>
                      )}
                    </Td>
                    <Td right>{fmtAmount(e.amount)}</Td>
                    <Td right>{fmtAmount(e.cumulative)}</Td>
                  </tr>
                ))}
              </tbody>
            </table>
            {q.data.expenses.length === 0 && <Empty>{t("noData")}</Empty>}
          </div>
        )}
      </Dialog>
      {adding && (
        <FormDialog
          title={t("addExpense")}
          onClose={() => setAdding(false)}
          fields={[
            { key: "expense_date", label: t("date"), type: "date", required: true },
            { key: "voucher_number", label: t("voucherNo"), required: true },
            { key: "particulars", label: t("particulars"), wide: true, required: true },
            { key: "payee", label: t("payee") },
            { key: "amount", label: t("spent"), type: "number", step: "0.01", required: true },
            {
              key: "override_reason",
              label: t("overrideReason"),
              type: "textarea",
              hint:
                lang === "gu"
                  ? `બાકી ગ્રાન્ટ ₹ ${fmtAmount(g?.balance)} કરતાં વધુ ખર્ચ માટે જ`
                  : `Only when spending more than the unspent ₹ ${fmtAmount(g?.balance)}`,
            },
          ]}
          onSubmit={async (v) => {
            await api(`/school/grants/${grantId}/expenses`, { method: "POST", body: v });
            qc.invalidateQueries({ queryKey: ["grant", grantId] });
            qc.invalidateQueries({ queryKey: ["grants"] });
          }}
        />
      )}
    </>
  );
}

export function GrantRegister({ schoolId }: { schoolId: string }) {
  const { t } = useI18n();
  const { can } = useSession();
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const list = useQuery({
    queryKey: ["grants", schoolId],
    queryFn: () => api<Grant[]>("/school/grants", { query: { school_id: schoolId } }),
  });
  const rows = list.data ?? [];
  return (
    <Card>
      <div className="flex flex-wrap gap-2 border-b border-border p-4">
        <span className="flex-1" />
        <ExportButton path="/school/grants/export" query={{ school_id: schoolId }} filename="grant-register.xlsx" />
        {can("register.write") && (
          <Button onClick={() => setAdding(true)}>
            <Plus size={16} /> {t("addGrant")}
          </Button>
        )}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className={THEAD}>
            <tr>
              <Th>{t("scheme")}</Th>
              <Th>{t("sanctionOrderNo")}</Th>
              <Th>{t("financialYear")}</Th>
              <Th right>{t("grantAmount")}</Th>
              <Th right>{t("spent")}</Th>
              <Th right>{t("balance")}</Th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map((g) => (
              <tr key={g.id} className="cursor-pointer hover:bg-surface-2" onClick={() => setOpen(g.id)}>
                <Td>{g.scheme}</Td>
                <Td>
                  {g.sanction_order_number}
                  <div className="text-xs text-muted">{fmtDate(g.sanction_date)}</div>
                </Td>
                <Td>{g.financial_year}</Td>
                <Td right>{fmtAmount(g.amount)}</Td>
                <Td right>{fmtAmount(g.spent)}</Td>
                <Td right className={g.overspent ? "text-danger font-medium" : "font-medium"}>
                  {fmtAmount(g.balance)}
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
          title={t("addGrant")}
          onClose={() => setAdding(false)}
          fields={[
            { key: "scheme", label: t("scheme"), wide: true, required: true },
            { key: "sanction_order_number", label: t("sanctionOrderNo"), required: true },
            { key: "sanction_date", label: t("sanctionDate"), type: "date", required: true },
            { key: "amount", label: t("grantAmount"), type: "number", step: "0.01", required: true },
            { key: "financial_year", label: t("financialYear"), hint: "2026-27" },
            { key: "received_date", label: t("receivedOn"), type: "date" },
            { key: "purpose", label: t("purpose"), type: "textarea" },
          ]}
          onSubmit={async (v) => {
            await api("/school/grants", { method: "POST", body: { ...v, id: crypto.randomUUID(), school_id: schoolId } });
            qc.invalidateQueries({ queryKey: ["grants"] });
          }}
        />
      )}
      {open && <GrantDetail grantId={open} onClose={() => setOpen(null)} />}
    </Card>
  );
}
