"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { fmtTime } from "@/components/offline";
import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, CardHeader, cn, Empty, PageHeader, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { ALL_EMPLOYEE_FIELDS, fmtDate } from "@/lib/employee-fields";
import { useI18n } from "@/lib/i18n";
import { discardChange, listOutbox, syncNow, useOfflineStatus } from "@/lib/offline";

type Row = { field: string; client: unknown; server: unknown; conflicting: boolean };
type Conflict = {
  id: string;
  entity: string;
  record_id: string;
  status: string;
  reason: string;
  base_version: number;
  server_version: number;
  op: string;
  fields: string[];
  comparison: Row[];
  created_at: string;
};

const show = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v));

function ConflictCard({ c }: { c: Conflict }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const [choice, setChoice] = useState<Record<string, "client" | "server">>(() => Object.fromEntries(c.fields.map((f) => [f, "server"])));
  const label = (k: string) => {
    const f = ALL_EMPLOYEE_FIELDS.find((x) => x.key === k);
    return f ? (lang === "gu" ? f.gu : f.en) : k;
  };
  const resolve = useMutation({
    mutationFn: (strategy: "server" | "client" | "merge") => {
      const fields =
        strategy === "merge"
          ? Object.fromEntries(c.comparison.filter((r) => r.conflicting).map((r) => [r.field, choice[r.field] === "client" ? r.client : r.server]))
          : undefined;
      return api(`/sync/conflicts/${c.id}/resolve`, { method: "POST", body: { strategy, fields } });
    },
    onSuccess: () => {
      toast(t("saved"));
      qc.invalidateQueries({ queryKey: ["conflicts"] });
      qc.invalidateQueries({ queryKey: ["sync-status"] });
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  const rows = c.comparison.filter((r) => r.conflicting || r.client !== r.server);
  return (
    <Card data-testid="conflict">
      <CardHeader
        title={`${c.entity} · ${c.record_id.slice(0, 8)}`}
        sub={`${c.reason} · v${c.base_version} → v${c.server_version} · ${fmtDate(c.created_at)}`}
        actions={<Badge tone="warning">{c.op}</Badge>}
      />
      <table className="w-full text-sm">
        <thead className="bg-surface-2 text-left text-xs text-muted">
          <tr>
            <th className="px-5 py-2">{t("field")}</th>
            <th className="px-2">{t("deviceValue")}</th>
            <th className="px-2">{t("serverValue")}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.field} className={cn("border-t border-border", r.conflicting && "bg-warning/10")}>
              <td className="px-5 py-2 font-medium">{label(r.field)}</td>
              {(["client", "server"] as const).map((side) => (
                <td key={side} className="px-2 py-1">
                  {r.conflicting ? (
                    <label className="flex cursor-pointer items-center gap-2">
                      <input type="radio" name={`${c.id}-${r.field}`} checked={choice[r.field] === side} onChange={() => setChoice((s) => ({ ...s, [r.field]: side }))} />
                      <span className="tabular">{show(r[side])}</span>
                    </label>
                  ) : (
                    <span className="tabular text-muted">{show(r[side])}</span>
                  )}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="flex flex-wrap justify-end gap-2 border-t border-border px-5 py-3">
        <Button variant="secondary" size="sm" onClick={() => resolve.mutate("server")} disabled={resolve.isPending}>
          {t("keepServer")}
        </Button>
        <Button variant="secondary" size="sm" onClick={() => resolve.mutate("client")} disabled={resolve.isPending}>
          {t("keepDevice")}
        </Button>
        <Button size="sm" onClick={() => resolve.mutate("merge")} disabled={resolve.isPending}>
          {t("mergeChosen")}
        </Button>
      </div>
    </Card>
  );
}

const ENTRY_TONE = { pending: "warning", sending: "warning", conflict: "danger", rejected: "danger" } as const;

/** Changes made on this device that the server has not confirmed yet. */
function DeviceChanges() {
  const { t } = useI18n();
  const qc = useQueryClient();
  const local = useOfflineStatus();
  // re-read the outbox whenever the counts or the last sync change
  const outbox = useQuery({
    queryKey: ["device-outbox", local.pending, local.conflicts, local.rejected, local.syncing],
    queryFn: listOutbox,
  });
  const run = useMutation({
    mutationFn: syncNow,
    onSuccess: () => qc.invalidateQueries(),
  });
  const discard = useMutation({
    mutationFn: (id: string) => discardChange(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["device-outbox"] }),
  });
  const entries = outbox.data ?? [];
  return (
    <Card data-testid="device-changes">
      <CardHeader
        title={t("deviceChanges")}
        sub={`${t("lastSaved")}: ${fmtTime(local.lastPullAt)}${local.lastError ? ` · ${local.lastError}` : ""}`}
        actions={
          <Button size="sm" variant="secondary" onClick={() => run.mutate()} disabled={run.isPending || local.syncing}>
            {t("syncNow")}
          </Button>
        }
      />
      {entries.length === 0 ? (
        <Empty>{t("noLocalChanges")}</Empty>
      ) : (
        <table className="w-full text-sm">
          <tbody>
            {entries.map((e) => (
              <tr key={e.change_id} className="border-t border-border first:border-0">
                <td className="px-5 py-2 font-medium">
                  {e.entity} · {e.record_id.slice(0, 8)}
                  <div className="text-xs text-muted">{e.changed_fields.join(", ")}</div>
                </td>
                <td className="px-2 tabular text-muted">{fmtTime(e.created_at)}</td>
                <td className="px-2">
                  <Badge tone={ENTRY_TONE[e.status]}>{e.status === "sending" ? "pending" : e.status}</Badge>
                  {e.last_error && <div className="text-xs text-muted">{e.last_error}</div>}
                </td>
                <td className="px-5 text-right">
                  {(e.status === "rejected" || e.status === "conflict") && (
                    <Button size="sm" variant="ghost" onClick={() => confirm(t("discardChange") + "?") && discard.mutate(e.change_id)}>
                      {t("discardChange")}
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

export default function SyncPage() {
  const { t } = useI18n();
  const status = useQuery({ queryKey: ["sync-status"], queryFn: () => api("/sync/status") });
  const conflicts = useQuery<Conflict[]>({ queryKey: ["conflicts"], queryFn: () => api("/sync/conflicts") });
  return (
    <>
      <PageHeader title={t("sync")} sub={status.data ? `${t("latestCursor")}: ${status.data.latest_cursor}` : undefined} />
      <Alert>
        Records are only marked synced after the server confirms them. Pay and pension fields edited on two devices are always sent here for review.
      </Alert>
      <div className="mt-6">
        <DeviceChanges />
      </div>
      <h2 className="mb-3 mt-6 font-semibold">{t("conflicts")}</h2>
      {conflicts.isLoading ? (
        <Spinner />
      ) : !conflicts.data?.length ? (
        <Card>
          <Empty>{t("noConflicts")}</Empty>
        </Card>
      ) : (
        <div className="flex flex-col gap-4">
          {conflicts.data.map((c) => (
            <ConflictCard key={c.id} c={c} />
          ))}
        </div>
      )}
    </>
  );
}
