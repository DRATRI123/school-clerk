"use client";

import { Command, Languages, LogOut, Menu, Moon, Sun } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { OfflineSync } from "@/components/offline";
import { useTheme } from "@/components/providers";
import { CommandPalette } from "@/components/shell/command-palette";
import { NAV } from "@/components/shell/nav";
import { NotificationBell } from "@/components/shell/notification-bell";
import { SyncPill } from "@/components/shell/sync-pill";
import { Select, cn } from "@/components/ui";
import { api, saveSession } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { clearOffline, unsentCount } from "@/lib/offline";
import { useSession } from "@/lib/session";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  const { ready, session, workspace, can, switchWorkspace } = useSession();
  const { t, lang, setLang } = useI18n();
  const { theme, toggle } = useTheme();
  const router = useRouter();
  const path = usePathname();
  // the mobile menu belongs to the page it was opened on, so navigating closes it
  const [menuAt, setMenuAt] = useState<string | null>(null);
  const menu = menuAt === path;
  const setMenu = (open: boolean) => setMenuAt(open ? path : null);

  useEffect(() => {
    if (ready && !session) router.replace("/login/");
  }, [ready, session, router]);
  if (!ready || !session || !workspace) return null;

  // the device copy belongs to one user and workspace: warn about unsent changes, then wipe it
  const leaveDeviceData = async () => {
    const n = await unsentCount();
    if (n > 0 && !confirm(`${n} ${t("unsentChangesConfirm")}`)) return false;
    await clearOffline();
    return true;
  };

  const signOut = async () => {
    if (!(await leaveDeviceData())) return;
    try {
      await api("/auth/logout", { method: "POST" });
    } catch {
      /* already signed out */
    }
    saveSession(null);
    router.replace("/login/");
  };

  return (
    <div className="flex min-h-screen">
      <aside
        className={cn(
          "fixed inset-y-0 left-0 z-40 w-64 border-r border-border bg-surface p-4 transition-transform md:static md:translate-x-0",
          menu ? "translate-x-0" : "-translate-x-full",
        )}
      >
        <Link href="/dashboard/" className="mb-6 flex items-center gap-2.5 px-2">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src="/icon.svg" alt="" className="h-8 w-8" />
          <span className="font-semibold leading-tight">{t("appName")}</span>
        </Link>
        <nav className="flex flex-col gap-0.5">
          {NAV.filter((n) => !n.perm || can(n.perm)).map((n) => {
            const active = path.startsWith(n.href);
            return (
              <Link
                key={n.href}
                href={n.href}
                className={cn(
                  "flex items-center gap-3 rounded-lg px-3 py-2 text-sm",
                  active ? "bg-accent font-medium text-primary" : "text-muted hover:bg-surface-2 hover:text-foreground",
                )}
              >
                <n.icon size={18} /> {t(n.label)}
              </Link>
            );
          })}
        </nav>
        {session.workspaces.length > 1 && (
          <div className="mt-6">
            <div className="mb-1 px-1 text-xs text-muted">{t("workspace")}</div>
            <Select
              value={workspace.workspace_id}
              onChange={async (e) => {
                const id = e.target.value;
                if (!(await leaveDeviceData())) return;
                switchWorkspace(id);
                router.push("/dashboard/");
              }}
            >
              {session.workspaces.map((w) => (
                <option key={w.workspace_id} value={w.workspace_id}>
                  {w.workspace_name}
                </option>
              ))}
            </Select>
          </div>
        )}
      </aside>
      {menu && <div className="fixed inset-0 z-30 bg-black/30 md:hidden" onClick={() => setMenu(false)} />}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b border-border bg-background/90 px-4 backdrop-blur">
          <button className="rounded p-2 hover:bg-surface-2 md:hidden" onClick={() => setMenu(true)} aria-label="Menu">
            <Menu size={18} />
          </button>
          <div className="min-w-0 truncate text-sm">
            <span className="font-medium">{workspace.workspace_name}</span>
            <span className="text-muted"> · {lang === "gu" && workspace.role_name_gu ? workspace.role_name_gu : workspace.role}</span>
          </div>
          <div className="ml-auto flex items-center gap-1">
            <button
              onClick={() => window.dispatchEvent(new Event("scp-command"))}
              className="hidden items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-xs text-muted hover:bg-surface-2 sm:flex"
            >
              <Command size={14} /> {t("search")} <kbd className="rounded bg-surface-2 px-1">Ctrl K</kbd>
            </button>
            <SyncPill />
            <NotificationBell />
            <button
              className="flex items-center gap-1 rounded-lg px-2 py-1.5 text-sm hover:bg-surface-2"
              onClick={() => setLang(lang === "gu" ? "en" : "gu")}
            >
              <Languages size={16} /> <span className="hidden sm:inline">{t("language")}</span>
            </button>
            <button className="rounded-lg p-2 hover:bg-surface-2" onClick={toggle} aria-label={t("theme")}>
              {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
            </button>
            <button className="rounded-lg p-2 hover:bg-surface-2" onClick={signOut} aria-label={t("signOut")} title={t("signOut")}>
              <LogOut size={16} />
            </button>
          </div>
        </header>
        <main className="mx-auto w-full max-w-7xl flex-1 p-4 md:p-8">{children}</main>
      </div>
      <CommandPalette />
      <OfflineSync />
    </div>
  );
}
