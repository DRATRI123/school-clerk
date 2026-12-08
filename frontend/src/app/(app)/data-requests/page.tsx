"use client";

// DPDP Act data-principal requests (access, correction, erasure) about employees and students:
// received → in progress → completed / refused, with the SLA date from the (draft, VERIFY) rule pack.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Plus } from "lucide-react";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Alert, Badge, Button, Card, CardHeader, Dialog, Empty, Field, Input, PageHeader, Select, Textarea } from "@/components/ui";
import { api, download } from "@/lib/api";
import { type Key, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

type Plan = {
  erase: { field: string; action: string }[];
  kept_fields: string[];
  retained: { entity: string; records: number; basis_en: string; basis_gu?: string; reference: string }[];
  review_manually: { entity: string; records: number }[];
};

type DataRequest = {
  id: string;
  subject_entity: "employee" | "student";
  subject_id: string;
  subject_name: string | null;
  request_type: "access" | "correction" | "erasure";
  requester_name: string | null;
  received_on: string;
  sla_due_on: string | null;
  status: "received" | "in_progress" | "completed" | "refused";
  overdue: boolean;
  refusal_reason: string | null;
  resolution_note: string | null;
  erasure_plan: Plan | null;
  erasure_proposed_by: string | null;
  outcome: { erased_fields: string[] } | null;
  details: string | null;
};

type Person = { id: string; name_en: string; name_gu?: string | null };

const TYPE: Record<DataRequest["request_type"], Key> = { access: "dprAccess", correction: "dprCorrection", erasure: "dprErasure" };
const STATUS: Record<DataRequest["status"], Key> = {
  received: "dprReceived",
  in_progress: "dprInProgress",
  completed: "dprCompleted",
  refused: "dprRefused",
};
const TONE = { received: "info", in_progress: "warning", completed: "success", refused: "neutral" } as const;

function NewRequest({ onDone }: { onDone: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const [subject, setSubject] = useState<"employee" | "student">("employee");
  const [q, setQ] = useState("");
  const [personId, setPersonId] = useState("");
  const [kind, setKind] = useState<DataRequest["request_type"]>("access");
  const [requester, setRequester] = useState("");
  const [received, setReceived] = useState(new Date().toISOString().slice(0, 10));
  const [details, setDetails] = useState("");
  const people = useQuery<{ items: Person[] }>({
    queryKey: ["dpr-people", subject, q],
    queryFn: () => api(subject === "employee" ? "/data/employees" : "/school/students", { query: { q, limit: 50 } }),
  });
  const create = useMutation({
    mutationFn: () =>
      api("/dpdp/requests", {
        method: "POST",
        body: {
          subject_entity: subject,
          subject_id: personId,
          request_type: kind,
          requester_name: requester || null,
          received_on: received,
          details: details || null,
        },
      }),
    onSuccess: onDone,
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        create.mutate();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label={t("dprSubject")}>
          <Select
            value={subject}
            onChange={(e) => {
              setSubject(e.target.value as "employee" | "student");
              setPersonId("");
            }}
          >
            <option value="employee">{t("employee")}</option>
            <option value="student">{t("students")}</option>
          </Select>
        </Field>
        <Field label={t("requestType")}>
          <Select value={kind} onChange={(e) => setKind(e.target.value as DataRequest["request_type"])}>
            {(Object.keys(TYPE) as DataRequest["request_type"][]).map((k) => (
              <option key={k} value={k}>
                {t(TYPE[k])}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("search")}>
          <Input value={q} onChange={(e) => setQ(e.target.value)} />
        </Field>
        <Field label={t("dprSubject")}>
          <Select required value={personId} onChange={(e) => setPersonId(e.target.value)}>
            <option value="">—</option>
            {(people.data?.items ?? []).map((p) => (
              <option key={p.id} value={p.id}>
                {p.name_gu || p.name_en}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={t("requesterName")}>
          <Input value={requester} onChange={(e) => setRequester(e.target.value)} />
        </Field>
        <Field label={t("receivedOn")}>
          <Input type="date" required value={received} onChange={(e) => setReceived(e.target.value)} />
        </Field>
      </div>
      <Field label={t("note")}>
        <Textarea rows={2} value={details} onChange={(e) => setDetails(e.target.value)} />
      </Field>
      <Button type="submit" className="self-start" disabled={!personId || create.isPending}>
        {t("save")}
      </Button>
    </form>
  );
}

function RequestActions({ r, refresh }: { r: DataRequest; refresh: () => void }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const { can, session } = useSession();
  const [noteFor, setNoteFor] = useState<"complete" | "refuse" | "approve" | null>(null);
  const [note, setNote] = useState("");
  const act = useMutation({
    mutationFn: (path: string) => api(`/dpdp/requests/${r.id}/${path}`, { method: "POST", body: noteFor ? { note } : undefined }),
    onSuccess: () => {
      setNoteFor(null);
      setNote("");
      refresh();
    },
    onError: (e) => toast(errorText(e), "danger"),
  });
  const pkg = useMutation({
    mutationFn: () => download(`/dpdp/requests/${r.id}/access-export`, undefined, `dpdp-access-${r.id.slice(0, 8)}.zip`),
    onError: (e) => toast(errorText(e), "danger"),
  });
  const open = r.status === "received" || r.status === "in_progress";
  const plan = r.erasure_plan;
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap gap-2">
        {r.status === "received" && (
          <Button size="sm" onClick={() => act.mutate("start")}>
            {t("startHandling")}
          </Button>
        )}
        {r.request_type === "access" && (r.status === "in_progress" || r.status === "completed") && can("data.export") && (
          <Button size="sm" variant="secondary" onClick={() => pkg.mutate()}>
            <Download size={14} /> {t("downloadPackage")}
          </Button>
        )}
        {r.status === "in_progress" && r.request_type !== "erasure" && (
          <Button size="sm" variant="secondary" onClick={() => setNoteFor("complete")}>
            {t("completeRequest")}
          </Button>
        )}
        {r.status === "in_progress" && r.request_type === "erasure" && (
          <Button size="sm" variant="secondary" onClick={() => act.mutate("erasure/propose")}>
            {t("proposeErasure")}
          </Button>
        )}
        {r.status === "in_progress" && plan && r.erasure_proposed_by !== session?.user_id && (
          <Button size="sm" variant="danger" onClick={() => setNoteFor("approve")}>
            {t("approveErasure")}
          </Button>
        )}
        {open && (
          <Button size="sm" variant="ghost" onClick={() => setNoteFor("refuse")}>
            {t("refuseRequest")}
          </Button>
        )}
      </div>
      {plan && r.status === "in_progress" && (
        <div className="rounded border border-border p-3 text-xs">
          <p>
            <b>{t("fieldsToErase")}:</b> {plan.erase.map((e) => e.field).join(", ") || "—"}
          </p>
          <p className="mt-1">
            <b>{t("retainedRecords")}:</b>
          </p>
          <ul className="list-disc pl-5">
            {plan.retained.map((x) => (
              <li key={x.entity}>
                {(lang === "gu" && x.basis_gu) || x.basis_en} ({x.records}) — <span className="text-muted">{x.reference}</span>
              </li>
            ))}
          </ul>
          <p className="mt-1 text-muted">{t("erasureSecondPerson")}</p>
        </div>
      )}
      {r.refusal_reason && <p className="text-xs text-muted">{r.refusal_reason}</p>}
      {r.outcome && <p className="text-xs text-muted">{r.outcome.erased_fields.join(", ")}</p>}
      <Dialog
        open={!!noteFor}
        onClose={() => setNoteFor(null)}
        title={noteFor === "refuse" ? t("refuseRequest") : noteFor === "approve" ? t("approveErasure") : t("completeRequest")}
      >
        <div className="flex flex-col gap-3">
          {noteFor === "approve" && <Alert tone="warning">{t("erasureSecondPerson")}</Alert>}
          <Field label={t("note")}>
            <Textarea rows={3} value={note} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <Button
            onClick={() => act.mutate(noteFor === "approve" ? "erasure/approve" : noteFor!)}
            disabled={note.trim().length < 5 || act.isPending}
            variant={noteFor === "complete" ? "primary" : "danger"}
          >
            {t("save")}
          </Button>
        </div>
      </Dialog>
    </div>
  );
}

export default function DataRequestsPage() {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const qc = useQueryClient();
  const [status, setStatus] = useState("");
  const [adding, setAdding] = useState(false);
  const list = useQuery<{ requests: DataRequest[]; notice_en: string; notice_gu: string }>({
    queryKey: ["dpdp-requests", status],
    queryFn: () => api("/dpdp/requests", { query: { status } }),
    enabled: can("data.requests"),
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["dpdp-requests"] });
  if (!can("data.requests")) return <Alert tone="danger">403</Alert>;
  return (
    <>
      <PageHeader
        title={t("dataRequests")}
        sub={t("dataRequestsHint")}
        actions={
          <Button onClick={() => setAdding(true)} data-testid="new-data-request">
            <Plus size={14} /> {t("newRequest")}
          </Button>
        }
      />
      {list.data && <Alert tone="warning">{lang === "gu" ? list.data.notice_gu : list.data.notice_en}</Alert>}
      <Card className="mt-4">
        <CardHeader
          title={t("dataRequests")}
          actions={
            <Select value={status} onChange={(e) => setStatus(e.target.value)} className="w-44">
              <option value="">—</option>
              {(Object.keys(STATUS) as DataRequest["status"][]).map((s) => (
                <option key={s} value={s}>
                  {t(STATUS[s])}
                </option>
              ))}
            </Select>
          }
        />
        {!list.data?.requests.length ? (
          <Empty>{t("noData")}</Empty>
        ) : (
          <ul className="divide-y divide-border">
            {list.data.requests.map((r) => (
              <li key={r.id} className="flex flex-col gap-2 px-5 py-3 text-sm" data-testid="data-request">
                <div className="flex flex-wrap items-center gap-2">
                  <b>{r.subject_name}</b>
                  <Badge tone="info">{t(TYPE[r.request_type])}</Badge>
                  <Badge tone={TONE[r.status]}>{t(STATUS[r.status])}</Badge>
                  {r.overdue && <Badge tone="danger">{t("overdue")}</Badge>}
                  <span className="text-muted">
                    {t("receivedOn")}: {r.received_on} · {t("dueOn")}: {r.sla_due_on ?? "—"}
                    {r.requester_name ? ` · ${t("requesterName")}: ${r.requester_name}` : ""}
                  </span>
                </div>
                {r.details && <p className="text-muted">{r.details}</p>}
                <RequestActions r={r} refresh={refresh} />
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Dialog open={adding} onClose={() => setAdding(false)} title={t("newRequest")} wide>
        <NewRequest
          onDone={() => {
            setAdding(false);
            refresh();
          }}
        />
      </Dialog>
    </>
  );
}
