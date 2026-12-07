"use client";

import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import { cn } from "@/components/ui";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

import { NAV } from "./nav";

type Item = { id: string; label: string; sub?: string; href: string };

/** Ctrl/⌘+K: jump to any page or employee. */
export function CommandPalette() {
  const { t } = useI18n();
  const { can } = useSession();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((o) => !o);
      } else if (e.key === "Escape") setOpen(false);
    };
    const onOpen = () => setOpen(true);
    window.addEventListener("keydown", onKey);
    window.addEventListener("scp-command", onOpen);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("scp-command", onOpen);
    };
  }, []);

  const people = useQuery({
    queryKey: ["employees", "palette", q],
    queryFn: () => api("/data/employees", { query: { q, limit: 6 } }),
    enabled: open && q.trim().length >= 2 && can("employee.read"),
  });

  const items: Item[] = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const pages = NAV.filter((n) => !n.perm || can(n.perm))
      .map((n) => ({ id: n.href, label: t(n.label), href: n.href }))
      .filter((p) => !needle || p.label.toLowerCase().includes(needle) || p.href.includes(needle));
    const extra: Item[] = [
      { id: "new-emp", label: `${t("new")}: ${t("employee")}`, href: "/employees/edit/" },
      { id: "new-form", label: `${t("new")}: ${t("formBuilder")}`, href: "/forms/builder/" },
    ].filter((p) => !needle || p.label.toLowerCase().includes(needle));
    const emps: Item[] = (people.data?.items ?? []).map((e: any) => ({
      id: e.id,
      label: e.name_gu || e.name_en,
      sub: [e.name_en, e.employee_code, e.designation].filter(Boolean).join(" · "),
      href: `/employees/view/?id=${e.id}`,
    }));
    return [...emps, ...pages, ...extra];
  }, [q, people.data, t, can]);

  if (!open) return null;

  const go = (it: Item) => {
    setOpen(false);
    setQ("");
    router.push(it.href);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/40 p-4 pt-[12vh]" onClick={() => setOpen(false)}>
      <div className="w-full max-w-xl overflow-hidden rounded-xl border border-border bg-surface shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-2 border-b border-border px-4">
          <Search size={18} className="text-muted" />
          <input
            autoFocus
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              setActive(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") setActive((a) => Math.min(a + 1, items.length - 1));
              if (e.key === "ArrowUp") setActive((a) => Math.max(a - 1, 0));
              if (e.key === "Enter" && items[active]) go(items[active]);
            }}
            placeholder={t("commandHint")}
            className="h-12 w-full bg-transparent text-sm outline-none"
            aria-label={t("commandHint")}
          />
        </div>
        <ul className="max-h-80 overflow-auto py-1" role="listbox">
          {items.map((it, i) => (
            <li
              key={it.id}
              role="option"
              aria-selected={i === active}
              onMouseEnter={() => setActive(i)}
              onClick={() => go(it)}
              className={cn("cursor-pointer px-4 py-2 text-sm", i === active && "bg-accent")}
            >
              <div>{it.label}</div>
              {it.sub && <div className="text-xs text-muted">{it.sub}</div>}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
