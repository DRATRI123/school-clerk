"use client";

import { useQuery } from "@tanstack/react-query";
import { CloudOff, RefreshCw, UploadCloud } from "lucide-react";
import Link from "next/link";

import { cn } from "@/components/ui";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useOfflineStatus } from "@/lib/offline";
import { useSession } from "@/lib/session";

/** Connection, unsent-change and conflict indicator. Never claims "synced" without a
 * server answer: changes made on this device count as waiting until a push confirms them. */
export function SyncPill() {
  const { t } = useI18n();
  const { can } = useSession();
  const local = useOfflineStatus();
  const status = useQuery({
    queryKey: ["sync-status"],
    queryFn: () => api("/sync/status"),
    enabled: can("sync.use"),
    refetchInterval: 30_000,
    retry: false,
  });
  if (!can("sync.use")) return null;
  const offline = status.isError || local.online === false;
  const conflicts = Math.max(offline ? 0 : (status.data?.open_conflicts ?? 0), local.conflicts);
  const waiting = local.pending + local.rejected;
  return (
    <Link
      href="/sync/"
      data-testid="sync-pill"
      className={cn(
        "flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium",
        offline ? "border-danger/40 text-danger" : conflicts || waiting ? "border-warning/60" : "border-border text-muted",
      )}
      title={t("sync")}
    >
      {offline ? <CloudOff size={14} /> : <RefreshCw size={14} className={cn(local.syncing && "animate-spin")} />}
      {offline ? t("offline") : conflicts ? `${conflicts} ${t("conflicts")}` : t("online")}
      {waiting > 0 && (
        <span className="flex items-center gap-0.5 rounded-full bg-warning/20 px-1.5 text-foreground" data-testid="sync-pending-count">
          <UploadCloud size={12} /> {waiting} {t("pendingChanges")}
        </span>
      )}
    </Link>
  );
}
