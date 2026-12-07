"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { Badge, Card, Empty, Input, PageHeader, Select, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

type Ev = { id: string; action: string; entity: string; record_id: string | null; actor_id: string | null; details: unknown; ip_address: string | null; created_at: string };

export default function AuditPage() {
  const { t } = useI18n();
  const [entity, setEntity] = useState("");
  const [q, setQ] = useState("");
  const log = useQuery<Ev[]>({ queryKey: ["audit", entity], queryFn: () => api("/audit", { query: { limit: 500, entity } }) });
  const rows = (log.data ?? []).filter((e) => !q || JSON.stringify(e).toLowerCase().includes(q.toLowerCase()));
  return (
    <>
      <PageHeader title={t("audit")} />
      <div className="mb-4 flex gap-3">
        <Select value={entity} onChange={(e) => setEntity(e.target.value)} className="w-56">
          <option value="">—</option>
          {["employee", "service_event", "form_definition", "form_submission", "document", "document_template", "membership"].map((x) => (
            <option key={x}>{x}</option>
          ))}
        </Select>
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("search")} className="max-w-sm" />
      </div>
      <Card>
        {log.isLoading ? (
          <Empty>
            <Spinner />
          </Empty>
        ) : !rows.length ? (
          <Empty>{t("noData")}</Empty>
        ) : (
          <table className="w-full text-sm">
            <tbody>
              {rows.map((e) => (
                <tr key={e.id} className="border-t border-border align-top first:border-0">
                  <td className="whitespace-nowrap px-5 py-2 tabular text-muted">{new Date(e.created_at).toLocaleString("en-IN")}</td>
                  <td className="px-2 py-2">
                    <Badge tone={e.action.includes("delete") ? "danger" : e.action.includes("approve") ? "success" : "info"}>{e.action}</Badge>
                  </td>
                  <td className="px-2 py-2">
                    {e.entity} <code className="text-xs text-muted">{e.record_id?.slice(0, 8)}</code>
                  </td>
                  <td className="max-w-md truncate px-2 py-2 font-mono text-xs text-muted" title={JSON.stringify(e.details)}>
                    {e.details ? JSON.stringify(e.details) : ""}
                  </td>
                  <td className="px-5 py-2 text-xs text-muted">{e.ip_address}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}
