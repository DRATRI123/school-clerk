"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { cn } from "@/components/ui";
import { api } from "@/lib/api";
import { pick, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";
import type { AppNotification } from "@/lib/workflow";

/** In-app notifications (workflow tasks assigned, records decided) with an unread count. */
export function NotificationBell() {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const router = useRouter();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const enabled = can("workflow.read");
  const count = useQuery<{ unread: number }>({
    queryKey: ["notifications-unread"],
    queryFn: () => api("/workflow/notifications/unread-count"),
    enabled,
    refetchInterval: 60_000,
    retry: false,
  });
  const list = useQuery<AppNotification[]>({
    queryKey: ["notifications"],
    queryFn: () => api("/workflow/notifications", { query: { limit: 20 } }),
    enabled: enabled && open,
  });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["notifications-unread"] });
    qc.invalidateQueries({ queryKey: ["notifications"] });
  };
  const read = useMutation({
    mutationFn: (id: string) => api(`/workflow/notifications/${id}/read`, { method: "POST" }),
    onSuccess: refresh,
  });
  const readAll = useMutation({
    mutationFn: () => api("/workflow/notifications/read-all", { method: "POST" }),
    onSuccess: refresh,
  });
  if (!enabled) return null;
  const unread = count.data?.unread ?? 0;

  const openOne = (n: AppNotification) => {
    if (!n.read_at) read.mutate(n.id);
    setOpen(false);
    if (n.link) router.push(n.link);
  };

  return (
    <div className="relative">
      <button
        className="relative rounded-lg p-2 hover:bg-surface-2"
        onClick={() => setOpen(!open)}
        aria-label={`${t("notifications")}${unread ? ` (${unread})` : ""}`}
        title={t("notifications")}
        data-testid="notification-bell"
      >
        <Bell size={16} />
        {unread > 0 && (
          <span className="absolute -right-0.5 -top-0.5 min-w-4 rounded-full bg-danger px-1 text-center text-[10px] font-semibold leading-4 text-white">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-30" onClick={() => setOpen(false)} />
          <div className="absolute right-0 z-40 mt-2 w-80 rounded-xl border border-border bg-surface shadow-xl">
            <div className="flex items-center justify-between border-b border-border px-4 py-2">
              <span className="text-sm font-semibold">{t("notifications")}</span>
              {unread > 0 && (
                <button className="text-xs text-primary hover:underline" onClick={() => readAll.mutate()}>
                  {t("markAllRead")}
                </button>
              )}
            </div>
            <div className="max-h-96 overflow-auto">
              {!list.data?.length ? (
                <div className="px-4 py-6 text-center text-sm text-muted">{t("noNotifications")}</div>
              ) : (
                list.data.map((n) => (
                  <button
                    key={n.id}
                    onClick={() => openOne(n)}
                    className={cn(
                      "block w-full border-t border-border px-4 py-2 text-left text-sm first:border-0 hover:bg-surface-2",
                      !n.read_at && "font-medium",
                    )}
                  >
                    <div className="flex items-start gap-2">
                      {!n.read_at && <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-primary" />}
                      <span>{pick(n, "title", lang)}</span>
                    </div>
                    <div className="text-xs text-muted">{new Date(n.updated_at).toLocaleString()}</div>
                  </button>
                ))
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
