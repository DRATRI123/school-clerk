"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, ShieldCheck, Upload } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, CardHeader, Empty, Field, Input, PageHeader, Select } from "@/components/ui";
import { type Workspace, api, download, loadSession, saveSession, setWorkspaceId } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

type Member = { membership_id: string; email: string; full_name: string; role: string; active: boolean };
type Sess = { id: string; device_name: string | null; ip_address: string | null; last_used_at: string; current: boolean };

function Members() {
  const { t } = useI18n();
  const toast = useToast();
  const qc = useQueryClient();
  const members = useQuery<Member[]>({ queryKey: ["members"], queryFn: () => api("/members") });
  const roles = useQuery<{ roles: Record<string, { name_en: string; name_gu?: string }> }>({ queryKey: ["roles"], queryFn: () => api("/roles") });
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("clerk");
  const add = useMutation({
    mutationFn: () => api("/members", { method: "POST", body: { email, role } }),
    onSuccess: () => {
      setEmail("");
      qc.invalidateQueries({ queryKey: ["members"] });
      toast(t("saved"));
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <Card>
      <CardHeader title={t("members")} />
      <ul className="divide-y divide-border">
        {(members.data ?? []).map((m) => (
          <li key={m.membership_id} className="flex items-center justify-between px-5 py-2 text-sm">
            <span>
              {m.full_name} <span className="text-muted">· {m.email}</span>
            </span>
            <Badge tone={m.role === "owner" ? "info" : "neutral"}>{m.role}</Badge>
          </li>
        ))}
      </ul>
      <form
        className="flex flex-wrap items-end gap-2 border-t border-border px-5 py-3"
        onSubmit={(e) => {
          e.preventDefault();
          add.mutate();
        }}
      >
        <Field label={t("email")} className="min-w-56 flex-1">
          <Input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
        </Field>
        <Field label={t("role")} className="w-44">
          <Select value={role} onChange={(e) => setRole(e.target.value)}>
            {Object.keys(roles.data?.roles ?? { clerk: 1 }).map((r) => (
              <option key={r}>{r}</option>
            ))}
          </Select>
        </Field>
        <Button type="submit" disabled={add.isPending}>
          {t("addMember")}
        </Button>
      </form>
    </Card>
  );
}

function Sessions() {
  const { t } = useI18n();
  const qc = useQueryClient();
  const sessions = useQuery<Sess[]>({ queryKey: ["sessions"], queryFn: () => api("/auth/sessions") });
  const revoke = useMutation({
    mutationFn: (id: string) => api(`/auth/sessions/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["sessions"] }),
  });
  return (
    <Card>
      <CardHeader title={t("sessions")} />
      {!sessions.data?.length ? (
        <Empty>{t("noData")}</Empty>
      ) : (
        <ul className="divide-y divide-border">
          {sessions.data.map((s) => (
            <li key={s.id} className="flex items-center justify-between gap-4 px-5 py-2 text-sm">
              <span>
                {s.device_name || "—"} <span className="text-muted">· {s.ip_address} · {new Date(s.last_used_at).toLocaleString("en-IN")}</span>
              </span>
              {s.current ? (
                <Badge tone="success">{t("thisDevice")}</Badge>
              ) : (
                <Button size="sm" variant="ghost" onClick={() => revoke.mutate(s.id)}>
                  {t("revoke")}
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function Mfa() {
  const { t } = useI18n();
  const toast = useToast();
  const me = useQuery<{ mfa_enabled: boolean }>({ queryKey: ["me"], queryFn: () => api("/auth/me") });
  const [setup, setSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [code, setCode] = useState("");
  const start = useMutation({ mutationFn: () => api("/auth/mfa/setup", { method: "POST" }), onSuccess: setSetup });
  const enable = useMutation({
    mutationFn: () => api("/auth/mfa/enable", { method: "POST", body: { code } }),
    onSuccess: () => {
      setSetup(null);
      me.refetch();
      toast(t("mfaEnabled"));
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <Card>
      <CardHeader title={t("mfa")} />
      <div className="flex flex-col gap-3 p-5 text-sm">
        {me.data?.mfa_enabled && !setup ? (
          <Alert>✓ {t("mfaEnabled")}</Alert>
        ) : !setup ? (
          <Button className="self-start" onClick={() => start.mutate()}>
            {t("enableMfa")}
          </Button>
        ) : (
          <>
            <p>Add this key to Google Authenticator / Microsoft Authenticator, then enter the 6-digit code.</p>
            <code className="break-all rounded bg-surface-2 p-2">{setup.secret}</code>
            <div className="flex gap-2">
              <Input inputMode="numeric" maxLength={6} value={code} onChange={(e) => setCode(e.target.value)} placeholder="123456" className="w-36" />
              <Button onClick={() => enable.mutate()} disabled={code.length !== 6}>
                {t("save")}
              </Button>
            </div>
          </>
        )}
      </div>
    </Card>
  );
}

type RestoreResult = { records: Record<string, number>; files: number; missing_files: number };

/** Owner only: download the whole workspace as one ZIP, or restore an export into a new, empty workspace. */
function DataPortability() {
  const { t } = useI18n();
  const toast = useToast();
  const [name, setName] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<RestoreResult | null>(null);
  const exp = useMutation({
    mutationFn: () => download("/portability/export", undefined, `scp-export-${new Date().toISOString().slice(0, 10)}.zip`),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const restore = useMutation({
    mutationFn: async () => {
      const ws = await api<{ workspace_id: string }>("/portability/workspaces", { method: "POST", body: { name } });
      const me = await api<{ workspaces: Workspace[] }>("/auth/me");
      const s = loadSession();
      if (s) saveSession({ ...s, workspaces: me.workspaces });
      setWorkspaceId(ws.workspace_id); // the restore goes into the new workspace
      const form = new FormData();
      form.append("file", file!);
      return api<RestoreResult>("/portability/restore", { method: "POST", form });
    },
    onSuccess: (r) => {
      setResult(r);
      toast(t("restored"));
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <Card>
      <CardHeader title={t("dataPortability")} />
      <div className="flex flex-col gap-4 p-5 text-sm">
        <div className="flex flex-col gap-2">
          <p className="text-muted">{t("exportHint")}</p>
          <Button className="self-start" onClick={() => exp.mutate()} disabled={exp.isPending} data-testid="export-workspace">
            <Download size={14} /> {t("exportWorkspace")}
          </Button>
        </div>
        <form
          className="flex flex-col gap-2 border-t border-border pt-4"
          onSubmit={(e) => {
            e.preventDefault();
            restore.mutate();
          }}
        >
          <p className="text-muted">{t("restoreHint")}</p>
          <Field label={t("newWorkspaceName")}>
            <Input required minLength={2} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label={t("exportFile")}>
            <Input type="file" accept=".zip,application/zip" required onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </Field>
          <Button type="submit" variant="secondary" className="self-start" disabled={!file || name.trim().length < 2 || restore.isPending}>
            <Upload size={14} /> {t("restoreWorkspace")}
          </Button>
          {result && (
            <Alert>
              ✓ {t("restored")}: {Object.values(result.records).reduce((a, b) => a + b, 0)} records, {result.files} files
            </Alert>
          )}
        </form>
      </div>
    </Card>
  );
}

export default function SettingsPage() {
  const { t } = useI18n();
  const { can, workspace } = useSession();
  return (
    <>
      <PageHeader title={t("settings")} sub={workspace ? `${t("workspace")}: ${workspace.workspace_name} · ${t("role")}: ${workspace.role}` : undefined} />
      <div className="grid gap-6 lg:grid-cols-2">
        {can("billing.manage") && (
          <Card>
            <CardHeader title={t("billing")} />
            <div className="p-5">
              <Link href="/settings/billing/" className="text-sm font-medium text-primary hover:underline">
                {t("billOpen")} →
              </Link>
            </div>
          </Card>
        )}
        {can("member.manage") && <Members />}
        <Sessions />
        <Mfa />
        {workspace?.role === "owner" && can("data.export") && <DataPortability />}
        {can("data.requests") && (
          <Card>
            <CardHeader title={t("dataRequests")} />
            <div className="flex flex-col gap-3 p-5 text-sm">
              <p className="text-muted">{t("dataRequestsHint")}</p>
              <Link href="/data-requests/" className="inline-flex items-center gap-1 self-start text-primary hover:underline" data-testid="data-requests-link">
                <ShieldCheck size={14} /> {t("dataRequests")}
              </Link>
            </div>
          </Card>
        )}
      </div>
    </>
  );
}
