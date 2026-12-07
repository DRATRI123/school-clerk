"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { AuthLayout } from "@/components/auth/auth-layout";
import { errorText } from "@/components/providers";
import { Alert, Button, Field, Input, Select } from "@/components/ui";
import { api, saveSession, setWorkspaceId } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

const schema = z.object({
  full_name: z.string().min(1),
  email: z.email(),
  password: z
    .string()
    .min(10, "10+ characters / ઓછામાં ઓછા ૧૦ અક્ષર")
    .regex(/[0-9]/, "include a digit / એક અંક જરૂરી")
    .regex(/[a-z]/, "lower-case letter / નાનો અક્ષર")
    .regex(/[A-Z]/, "upper-case letter / મોટો અક્ષર"),
  account_type: z.enum(["individual", "school", "organization", "professional"]),
  organization_name: z.string().optional(),
});

export default function RegisterPage() {
  const { t, lang } = useI18n();
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const form = useForm<z.infer<typeof schema>>({
    resolver: zodResolver(schema),
    defaultValues: { account_type: "school" },
  });
  const e = form.formState.errors;

  const onSubmit = form.handleSubmit(async (v) => {
    setError(null);
    try {
      const r = await api("/auth/register", { method: "POST", auth: false, body: { ...v, preferred_language: lang } });
      saveSession({ access_token: r.access_token, refresh_token: r.refresh_token, user_id: r.user_id, workspaces: r.workspaces });
      setWorkspaceId(r.workspace_id);
      router.replace("/dashboard/");
    } catch (err) {
      setError(errorText(err));
    }
  });

  return (
    <AuthLayout title={t("register")}>
      <form onSubmit={onSubmit} className="flex flex-col gap-4">
        {error && <Alert tone="danger">{error}</Alert>}
        <Field label={t("fullName")} error={e.full_name?.message}>
          <Input autoComplete="name" {...form.register("full_name")} />
        </Field>
        <Field label={t("email")} error={e.email?.message}>
          <Input type="email" autoComplete="email" {...form.register("email")} />
        </Field>
        <Field label={t("password")} error={e.password?.message}>
          <Input type="password" autoComplete="new-password" {...form.register("password")} />
        </Field>
        <Field label={t("accountType")}>
          <Select {...form.register("account_type")}>
            <option value="individual">{t("acct_individual")}</option>
            <option value="school">{t("acct_school")}</option>
            <option value="organization">{t("acct_organization")}</option>
            <option value="professional">{t("acct_professional")}</option>
          </Select>
        </Field>
        <Field label={t("organization")}>
          <Input {...form.register("organization_name")} />
        </Field>
        <Button type="submit" disabled={form.formState.isSubmitting}>
          {t("register")}
        </Button>
        <p className="text-center text-sm text-muted">
          {t("haveAccount")}{" "}
          <Link className="text-primary underline" href="/login/">
            {t("signIn")}
          </Link>
        </p>
      </form>
    </AuthLayout>
  );
}
