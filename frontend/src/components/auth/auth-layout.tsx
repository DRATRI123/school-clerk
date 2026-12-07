"use client";

import { Languages, Moon, Sun } from "lucide-react";

import { useTheme } from "@/components/providers";
import { Card } from "@/components/ui";
import { useI18n } from "@/lib/i18n";

export function AuthLayout({ title, children }: { title: string; children: React.ReactNode }) {
  const { t, lang, setLang } = useI18n();
  const { theme, toggle } = useTheme();
  return (
    <main className="flex min-h-screen items-center justify-center p-4">
      <div className="w-full max-w-md">
        <div className="mb-6 flex items-center justify-between">
          <div className="flex items-center gap-3">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/icon.svg" alt="" className="h-10 w-10" />
            <div>
              <div className="font-semibold leading-tight">{t("appName")}</div>
              <div className="text-xs text-muted">{lang === "gu" ? "SCHOOL CLERK PRO" : "સ્કૂલ ક્લાર્ક પ્રો"}</div>
            </div>
          </div>
          <div className="flex gap-1">
            <button
              className="flex items-center gap-1 rounded-lg px-2 py-1 text-sm hover:bg-surface-2"
              onClick={() => setLang(lang === "gu" ? "en" : "gu")}
            >
              <Languages size={16} /> {t("language")}
            </button>
            <button className="rounded-lg p-2 hover:bg-surface-2" onClick={toggle} aria-label={t("theme")}>
              {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
            </button>
          </div>
        </div>
        <Card className="p-6">
          <h1 className="mb-5 text-xl font-semibold">{title}</h1>
          {children}
        </Card>
      </div>
    </main>
  );
}
