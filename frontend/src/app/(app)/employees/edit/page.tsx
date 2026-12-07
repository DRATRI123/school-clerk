"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";
import { useForm } from "react-hook-form";

import { errorText, useToast } from "@/components/providers";
import { Alert, Button, Card, CardHeader, Field, Input, PageHeader, Select, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { ALL_EMPLOYEE_FIELDS, EMPLOYEE_SECTIONS, type EmpField } from "@/lib/employee-fields";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

type Values = Record<string, string>;

function toForm(emp: any): Values {
  const v: Values = {};
  for (const f of ALL_EMPLOYEE_FIELDS) v[f.key] = emp?.[f.key] == null ? "" : String(emp[f.key]).slice(0, f.type === "date" ? 10 : undefined);
  return v;
}

function toApi(f: EmpField, v: string) {
  if (v === "" || v == null) return null;
  if (f.key === "seniority_number") return Number(v);
  return v.trim();
}

function EmployeeEditor() {
  const id = useSearchParams().get("id");
  const { t, lang } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const router = useRouter();
  const qc = useQueryClient();

  const existing = useQuery({ queryKey: ["employee", id], queryFn: () => api(`/data/employees/${id}`), enabled: !!id });
  const form = useForm<Values>({ defaultValues: toForm(null) });
  useEffect(() => {
    if (existing.data) form.reset(toForm(existing.data));
  }, [existing.data, form]);

  const save = useMutation({
    mutationFn: async (values: Values) => {
      const dirty = form.formState.dirtyFields;
      const fields: Record<string, unknown> = {};
      for (const f of ALL_EMPLOYEE_FIELDS) {
        // send only changed fields: masked sensitive values are never sent back
        if (id ? dirty[f.key] : values[f.key] !== "") fields[f.key] = toApi(f, values[f.key]);
      }
      if (id) return api(`/data/employees/${id}`, { method: "PATCH", body: { fields, expected_version: existing.data?.version } });
      return api("/data/employees", { method: "POST", body: { id: crypto.randomUUID(), fields } });
    },
    onSuccess: (emp) => {
      qc.invalidateQueries({ queryKey: ["employees"] });
      qc.invalidateQueries({ queryKey: ["employee", emp.id] });
      toast(t("saved"));
      router.push(`/employees/view/?id=${emp.id}`);
    },
    onError: (e) => toast(errorText(e), "danger"),
  });

  const canSensitive = can("employee.sensitive.read");
  return (
    <>
      <PageHeader title={id ? `${t("edit")}: ${existing.data?.name_gu || existing.data?.name_en || ""}` : t("newEmployee")} />
      <form onSubmit={form.handleSubmit((v) => save.mutate(v))} className="flex flex-col gap-6">
        {save.isError && <Alert tone="danger">{errorText(save.error)}</Alert>}
        {EMPLOYEE_SECTIONS.map((section) => (
          <Card key={section.id}>
            <CardHeader title={t(section.titleKey)} />
            <div className="grid gap-4 p-5 sm:grid-cols-2 lg:grid-cols-3">
              {section.fields.map((f) => {
                const label = lang === "gu" ? f.gu : f.en;
                const disabled = (f.perm && !can(f.perm)) || (f.sensitive && !!id && !canSensitive);
                const reg = form.register(f.key, f.key === "name_en" ? { required: "Required / ફરજિયાત" } : undefined);
                return (
                  <Field key={f.key} label={label} error={form.formState.errors[f.key]?.message as string} className={f.type === "textarea" ? "sm:col-span-2 lg:col-span-3" : ""}>
                    {f.type === "select" ? (
                      <Select disabled={disabled} {...reg}>
                        <option value="">—</option>
                        {f.options!.map((o) => (
                          <option key={o.value} value={o.value}>
                            {lang === "gu" ? o.gu : o.en}
                          </option>
                        ))}
                      </Select>
                    ) : f.type === "textarea" ? (
                      <Textarea rows={2} disabled={disabled} {...reg} />
                    ) : (
                      <Input
                        type={f.type === "date" ? "date" : "text"}
                        inputMode={f.type === "number" ? "decimal" : undefined}
                        disabled={disabled}
                        autoComplete="off"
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
          <Button type="submit" disabled={save.isPending}>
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

export default function Page() {
  return (
    <Suspense>
      <EmployeeEditor />
    </Suspense>
  );
}
