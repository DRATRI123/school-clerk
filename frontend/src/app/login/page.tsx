"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { AuthLayout } from "@/components/auth/auth-layout";
import { errorText } from "@/components/providers";
import { Alert, Button, Field, Input } from "@/components/ui";
import { ApiError, api, saveSession } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

const schema = z.object({
  email: z.email(),
  password: z.string().min(1),
  mfa_code: z.string().optional(),
});

export default function LoginPage() {
  const { t } = useI18n();
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [needMfa, setNeedMfa] = useState(false);
  const form = useForm<z.infer<typeof schema>>({ resolver: zodResolver(schema) });

  const onSubmit = form.handleSubmit(async (v) => {
    setError(null);
    try {
      const r = await api("/auth/login", {
        method: "POST",
        auth: false,
        body: { ...v, mfa_code: v.mfa_code || undefined, device_name: navigator.userAgent.slice(0, 120) },
      });
      saveSession({ access_token: r.access_token, refresh_token: r.refresh_token, user_id: r.user_id, workspaces: r.workspaces });
      router.replace("/dashboard/");
    } catch (e) {
      if (e instanceof ApiError && e.code === "mfa_required") setNeedMfa(true);
      else setError(errorText(e));
    }
  });

  return (
    <AuthLayout title={t("signIn")}>
      <form onSubmit={onSubmit} className="flex flex-col gap-4">
        {error && <Alert tone="danger">{error}</Alert>}
        <Field label={t("email")} error={form.formState.errors.email?.message}>
          <Input type="email" autoComplete="username" {...form.register("email")} />
        </Field>
        <Field label={t("password")}>
          <Input type="password" autoComplete="current-password" {...form.register("password")} />
        </Field>
        {needMfa && (
          <Field label={t("mfaCode")}>
            <Input inputMode="numeric" autoComplete="one-time-code" autoFocus {...form.register("mfa_code")} />
          </Field>
        )}
        <Button type="submit" disabled={form.formState.isSubmitting}>
          {t("signIn")}
        </Button>
        <p className="text-center text-sm text-muted">
          {t("noAccount")}{" "}
          <Link className="text-primary underline" href="/register/">
            {t("register")}
          </Link>
        </p>
      </form>
    </AuthLayout>
  );
}
