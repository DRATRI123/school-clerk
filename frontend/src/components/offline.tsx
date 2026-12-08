"use client";

// Offline UI pieces: the "showing data saved on this device" banner, per-record sync
// badges, the provisional-number badge, the background sync runner and the service
// worker registration with its "update available — reload" prompt.

import { useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { Alert, Badge, Button } from "@/components/ui";
import { useI18n } from "@/lib/i18n";
import { type LocalRow, provisionalLabel, syncNow } from "@/lib/offline";
import { useSession } from "@/lib/session";

const SYNC_EVERY_MS = 60_000;
let updateRequested = false;

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
}

/** Shown when a page answers from the device instead of the server. */
export function OfflineBanner({ at }: { at: string | null | undefined }) {
  const { t } = useI18n();
  if (at === null || at === undefined) return null;
  return (
    <div className="mb-4" data-testid="offline-banner">
      <Alert tone="warning">{at ? `${t("offlineSavedAt")} ${fmtTime(at)}` : t("offlineNothingSaved")}</Alert>
    </div>
  );
}

/** Sync state of one record; nothing for records the server has confirmed. */
export function SyncBadge({ row }: { row: Partial<LocalRow> | null | undefined }) {
  const { t } = useI18n();
  if (!row?._sync || row._sync === "synced") return null;
  if (row._sync === "conflict")
    return (
      <Link href="/sync/" onClick={(e) => e.stopPropagation()}>
        <Badge tone="danger">{t("syncConflict")}</Badge>
      </Link>
    );
  if (row._sync === "rejected")
    return (
      <span title={row._error ?? undefined}>
        <Link href="/sync/" onClick={(e) => e.stopPropagation()}>
          <Badge tone="danger">{t("syncRejected")}</Badge>
        </Link>
      </span>
    );
  return (
    <span data-testid="sync-pending">
      <Badge tone="warning">{t("pendingSync")}</Badge>
    </span>
  );
}

/** A number the server has not assigned yet (offline-created register entries, certificates). */
export function NumberCell({ row, value }: { row: Partial<LocalRow> & { id: string }; value: React.ReactNode }) {
  const { t } = useI18n();
  if (!row._provisional) return <>{value}</>;
  return (
    <span className="inline-flex items-center gap-1.5" data-testid="provisional-number">
      <span className="tabular text-muted">{provisionalLabel(row)}</span>
      <Badge tone="warning">{t("provisionalNumber")}</Badge>
    </span>
  );
}

/** Background sync for the signed-in workspace: on sign-in, on reconnect and every minute. */
export function OfflineSync() {
  const { session, workspace, can } = useSession();
  const qc = useQueryClient();
  const enabled = !!session && !!workspace && can("sync.use");
  const ws = workspace?.workspace_id;
  useEffect(() => {
    if (!enabled) return;
    const run = (e?: Event) =>
      void syncNow({ reconnected: e?.type === "online" }).then((r) => {
        // pages showing server data refresh once the server has taken local changes
        if (r && (r.pushed || r.resolved_conflicts || r.conflicts || r.rejected)) void qc.invalidateQueries();
      });
    run();
    window.addEventListener("online", run);
    const id = window.setInterval(() => run(), SYNC_EVERY_MS);
    return () => {
      window.removeEventListener("online", run);
      window.clearInterval(id);
    };
  }, [enabled, ws, qc]);
  return null;
}

/** Registers /sw.js in production builds and offers a reload when a new version is waiting. */
export function ServiceWorkerManager() {
  const { t } = useI18n();
  const [waiting, setWaiting] = useState<ServiceWorker | null>(null);
  useEffect(() => {
    if (process.env.NODE_ENV !== "production" || !("serviceWorker" in navigator)) return;
    let reg: ServiceWorkerRegistration | null = null;
    let reloading = false;
    const onController = () => {
      // only after the user asked for the new version (the first install also takes control)
      if (reloading || !updateRequested) return;
      reloading = true;
      window.location.reload();
    };
    const track = (r: ServiceWorkerRegistration) => {
      // a worker waiting while another controls the page is a new version
      if (r.waiting && navigator.serviceWorker.controller) setWaiting(r.waiting);
      r.addEventListener("updatefound", () => {
        const sw = r.installing;
        sw?.addEventListener("statechange", () => {
          if (sw.state === "installed" && navigator.serviceWorker.controller) setWaiting(sw);
        });
      });
    };
    navigator.serviceWorker
      .register("/sw.js", { scope: "/" })
      .then((r) => {
        reg = r;
        track(r);
      })
      .catch(() => {
        /* no offline shell: the app still works online */
      });
    navigator.serviceWorker.addEventListener("controllerchange", onController);
    const id = window.setInterval(() => void reg?.update().catch(() => {}), 30 * 60_000);
    return () => {
      navigator.serviceWorker.removeEventListener("controllerchange", onController);
      window.clearInterval(id);
    };
  }, []);
  if (!waiting) return null;
  return (
    <div
      role="status"
      data-testid="update-available"
      className="fixed bottom-4 left-4 z-[60] flex items-center gap-3 rounded-lg border border-border bg-surface px-4 py-3 text-sm shadow-lg"
    >
      <span>{t("updateAvailable")}</span>
      <Button
        size="sm"
        onClick={() => {
          updateRequested = true;
          waiting.postMessage({ type: "SKIP_WAITING" });
        }}
      >
        <RefreshCw size={14} /> {t("reload")}
      </Button>
    </div>
  );
}
