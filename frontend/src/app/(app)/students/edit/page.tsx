"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";
import { useForm } from "react-hook-form";

import { errorText, useToast } from "@/components/providers";
import { SchoolPicker, useSchool } from "@/components/school-picker";
import { Alert, Button, Card, CardHeader, Field, Input, PageHeader, Select, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { ALL_STUDENT_FIELDS, STUDENT_SECTIONS, type Student, type StudentField } from "@/lib/school-admin";
import { useSession } from "@/lib/session";

type Values = Record<string, string>;

function toForm(s: Student | null | undefined): Values {
  const v: Values = {};
  for (const f of ALL_STUDENT_FIELDS) {
    const raw = s?.[f.key];
    v[f.key] = raw == null ? (f.key === "status" ? "studying" : "") : String(raw).slice(0, f.type === "date" ? 10 : undefined);
  }
  return v;
}

function toApi(f: StudentField, v: string) {
  if (v === "" || v == null) return null;
  if (f.type === "number") return Number(v);
  return v.trim();
}

function StudentEditor() {
  const id = useSearchParams().get("id");
  const { t, lang } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const router = useRouter();
  const qc = useQueryClient();
  const school = useSchool();

  const existing = useQuery({
    queryKey: ["student", id],
    queryFn: () => api<{ student: Student }>(`/school/students/${id}`),
    enabled: !!id,
  });
  const form = useForm<Values>({ defaultValues: toForm(null) });
  useEffect(() => {
    if (existing.data) form.reset(toForm(existing.data.student));
  }, [existing.data, form]);

  const save = useMutation({
    mutationFn: async (values: Values) => {
      const dirty = form.formState.dirtyFields;
      const fields: Record<string, unknown> = {};
      for (const f of ALL_STUDENT_FIELDS) {
        // only changed fields: a masked Aadhaar is never sent back
        if (id ? dirty[f.key] : values[f.key] !== "") fields[f.key] = toApi(f, values[f.key]);
      }
      if (id) {
        return api<Student>(`/school/students/${id}`, {
          method: "PATCH",
          body: { ...fields, expected_version: existing.data?.student.version },
        });
      }
      return api<Student>("/school/students", {
        method: "POST",
        body: { ...fields, id: crypto.randomUUID(), school_id: school.schoolId },
      });
    },
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: ["students"] });
      qc.invalidateQueries({ queryKey: ["student", s.id] });
      toast(t("saved"));
      router.push(`/students/view/?id=${s.id}`);
    },
    onError: (e) => toast(errorText(e), "danger"),
  });

  const canSensitive = can("student.sensitive.write");
  const current = existing.data?.student;
  return (
    <>
      <PageHeader
        title={id ? `${t("edit")}: ${current?.name_gu || current?.name_en || ""}` : t("newStudent")}
        actions={!id && <SchoolPicker state={school} />}
      />
      <form onSubmit={form.handleSubmit((v) => save.mutate(v))} className="flex flex-col gap-6">
        {save.isError && <Alert tone="danger">{errorText(save.error)}</Alert>}
        {STUDENT_SECTIONS.map((section) => (
          <Card key={section.id}>
            <CardHeader title={lang === "gu" ? section.gu : section.en} />
            <div className="grid gap-4 p-5 sm:grid-cols-2 lg:grid-cols-3">
              {section.fields.map((f) => {
                const label = lang === "gu" ? f.gu : f.en;
                const disabled = !!f.sensitive && !canSensitive;
                const reg = form.register(f.key, f.required ? { required: "Required / ફરજિયાત" } : undefined);
                return (
                  <Field
                    key={f.key}
                    label={label}
                    error={form.formState.errors[f.key]?.message as string}
                    className={f.type === "textarea" ? "sm:col-span-2 lg:col-span-3" : ""}
                  >
                    {f.type === "select" ? (
                      <Select disabled={disabled} {...reg}>
                        <option value="">—</option>
                        {f.options?.map((o) => (
                          <option key={o.value} value={o.value}>
                            {lang === "gu" ? o.gu : o.en}
                          </option>
                        ))}
                      </Select>
                    ) : f.type === "textarea" ? (
                      <Textarea rows={2} disabled={disabled} {...reg} />
                    ) : (
                      <Input
                        type={f.type === "date" ? "date" : f.type === "number" ? "number" : "text"}
                        disabled={disabled}
                        inputMode={f.sensitive ? "numeric" : undefined}
                        {...reg}
                      />
                    )}
                  </Field>
                );
              })}
            </div>
          </Card>
        ))}
        <div className="flex gap-2">
          <Button type="submit" disabled={save.isPending || (!id && !school.schoolId)}>
            {save.isPending ? t("saving") : t("save")}
          </Button>
          <Button type="button" variant="secondary" onClick={() => router.back()}>
            {t("cancel")}
          </Button>
        </div>
      </form>
    </>
  );
}

export default function StudentEditPage() {
  return (
    <Suspense>
      <StudentEditor />
    </Suspense>
  );
}
