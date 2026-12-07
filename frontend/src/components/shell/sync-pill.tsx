"use client";

import { useQuery } from "@tanstack/react-query";
import { CloudOff, RefreshCw } from "lucide-react";
import Link from "next/link";

import { cn } from "@/components/ui";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

/** Connection + conflict indicator. Never claims "synced" without a server answer. */
export function SyncPill() {
  const { t } = useI18n();
  const { can } = useSession();
  const status = useQuery({
    queryKey: ["sync-status"],
    queryFn: () => api("/sync/status"),
    enabled: can("sync.use"),
    refetchInterval: 30_000,
    retry: false,
  });
  if (!can("sync.use")) return null;
  const offline = status.isError;
  const conflicts = status.data?.open_conflicts ?? 0;
  return (
    <Link
      href="/sync/"
      className={cn(
        "flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium",
        offline ? "border-danger/40 text-danger" : conflicts ? "border-warning/60" : "border-border text-muted",
      )}
      title={t("sync")}
    >
      {offline ? <CloudOff size={14} /> : <RefreshCw size={14} />}
      {offline ? t("offline") : conflicts ? `${conflicts} ${t("conflicts")}` : t("online")}
    </Link>
  );
}
