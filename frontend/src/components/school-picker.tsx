"use client";

// School selector shared by the school-administration pages (students, GR, attendance, registers).
// The choice is remembered per browser; with no school yet, a school can be added inline.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Button, Input, Select } from "@/components/ui";
import { api } from "@/lib/api";
import { pick, useI18n } from "@/lib/i18n";
import { localRows, orLocal } from "@/lib/offline";
import { storedSchool, storeSchool } from "@/lib/school-admin";
import { useSession } from "@/lib/session";

export type School = { id: string; name_en: string; name_gu?: string | null; [k: string]: any };

export function useSchool() {
  const schools = useQuery({
    queryKey: ["schools"],
    queryFn: () =>
      orLocal(
        () => api<{ items: School[] }>("/data/schools", { query: { limit: 500 } }),
        async () => ({ items: (await localRows("school")) as unknown as School[] }),
      ),
  });
  const [chosen, setChosen] = useState<string | null>(() => storedSchool());
  const list = schools.data?.items ?? [];
  // derive during render: a remembered school that no longer exists falls back to the first one
  const schoolId = list.some((s) => s.id === chosen) ? chosen : (list[0]?.id ?? null);
  const school = list.find((s) => s.id === schoolId) ?? null;
  const select = (id: string) => {
    storeSchool(id);
    setChosen(id);
  };
  return { schools: list, loading: schools.isLoading, schoolId, school, select };
}

export function SchoolPicker({ state }: { state: ReturnType<typeof useSchool> }) {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const add = useMutation({
    mutationFn: () =>
      api<School>("/data/schools", {
        method: "POST",
        body: { id: crypto.randomUUID(), fields: lang === "gu" ? { name_en: name, name_gu: name } : { name_en: name } },
      }),
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ["schools"] });
      state.select(s.id);
      setName("");
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  if (state.loading) return null;
  if (state.schools.length === 0) {
    if (!can("school.write")) return <span className="text-sm text-muted">{t("noSchoolYet")}</span>;
    return (
      <form
        className="flex items-center gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (name.trim()) add.mutate();
        }}
      >
        <Input value={name} onChange={(e) => setName(e.target.value)} placeholder={t("schoolName")} className="w-64" />
        <Button size="sm" type="submit" disabled={!name.trim() || add.isPending}>
          {t("addSchool")}
        </Button>
      </form>
    );
  }
  return (
    <Select
      aria-label={t("school")}
      value={state.schoolId ?? ""}
      onChange={(e) => state.select(e.target.value)}
      className="w-64"
    >
      {state.schools.map((s) => (
        <option key={s.id} value={s.id}>
          {pick(s, "name", lang)}
        </option>
      ))}
    </Select>
  );
}
