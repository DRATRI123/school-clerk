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
import { enqueue, saveOrQueue, useOfflineStatus } from "@/lib/offline";
import { employeeQuery } from "@/lib/offline/queries";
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

  const existing = useQuery(employeeQuery(id));
  const emp = existing.data?.data;
  const sync = useOfflineStatus();
  const offline = !!existing.data?.offlineAt || sync.online === false || (typeof navigator !== "undefined" && navigator.onLine === false);
  const form = useForm<Values>({ defaultValues: toForm(null) });
  useEffect(() => {
    if (emp) form.reset(toForm(emp));
  }, [emp, form]);

  const save = useMutation({
    mutationFn: async (values: Values) => {
      const dirty = form.formState.dirtyFields;
      const fields: Record<string, unknown> = {};
      for (const f of ALL_EMPLOYEE_FIELDS) {
        // send only changed fields: masked sensitive values are never sent back
        if (id ? dirty[f.key] : values[f.key] !== "") fields[f.key] = toApi(f, values[f.key]);
      }
      const rid = id ?? crypto.randomUUID(); // generated here, so an offline create keeps its id
      // offline, the change goes to the device outbox (without sensitive fields) and is
      // pushed through /sync on reconnect; it shows as "waiting to sync" until then
      const change = { entity: "employee", recordId: rid, baseVersion: emp?.version ?? 0, fields };
      if (emp?._local) return { id: rid, queued: !!(await enqueue(change)) }; // not on the server yet
      const { result, queued } = await saveOrQueue(
        () =>
          id
            ? api(`/data/employees/${id}`, { method: "PATCH", body: { fields, expected_version: emp?.version } })
            : api("/data/employees", { method: "POST", body: { id: rid, fields } }),
        change,
      );
      return { id: result?.id ?? rid, queued: !!queued };
    },
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["employees"] });
      qc.invalidateQueries({ queryKey: ["employee", r.id] });
      toast(r.queued ? t("savedOffline") : t("saved"));
      router.push(`/employees/view/?id=${r.id}`);
    },
    onError: (e) => toast(errorText(e), "danger"),
  });

  const canSensitive = can("employee.sensitive.read");
  return (
    <>
      <PageHeader title={id ? `${t("edit")}: ${emp?.name_gu || emp?.name_en || ""}` : t("newEmployee")} />
      <form onSubmit={form.handleSubmit((v) => save.mutate(v))} className="flex flex-col gap-6">
        {save.isError && <Alert tone="danger">{errorText(save.error)}</Alert>}
        {offline && <Alert tone="warning">{t("offlineSensitiveHint")}</Alert>}
        {EMPLOYEE_SECTIONS.map((section) => (
          <Card key={section.id}>
            <CardHeader title={t(section.titleKey)} />
            <div className="grid gap-4 p-5 sm:grid-cols-2 lg:grid-cols-3">
              {section.fields.map((f) => {
                const label = lang === "gu" ? f.gu : f.en;
                // sensitive values are never kept on the device: they are entered online only
                const disabled = (f.perm && !can(f.perm)) || (f.sensitive && ((!!id && !canSensitive) || offline));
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
