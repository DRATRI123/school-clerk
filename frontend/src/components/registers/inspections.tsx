"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useState } from "react";

import { Badge, Button, Card, Dialog, Empty, Spinner, Tabs } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

import { ExportButton, FormDialog, THEAD, Td, Th } from "./common";

type Inspection = {
  id: string;
  visit_date: string;
  officer_name: string;
  designation?: string | null;
  purpose?: string | null;
  remarks?: string | null;
  points_total: number;
  points_open: number;
};
type Point = {
  id: string;
  version: number;
  inspection_id: string;
  serial: number;
  point: string;
  status: "open" | "in_progress" | "complied";
  action_taken?: string | null;
  compliance_date?: string | null;
  visit_date?: string;
  officer_name?: string;
  days_open?: number;
};

function StatusBadge({ status }: { status: Point["status"] }) {
  const { t } = useI18n();
  if (status === "complied") return <Badge tone="success">{t("pointComplied")}</Badge>;
  if (status === "in_progress") return <Badge tone="info">{t("pointInProgress")}</Badge>;
  return <Badge tone="warning">{t("pointOpen")}</Badge>;
}

function PointDialog({ point, onClose, onSaved }: { point: Point; onClose: () => void; onSaved: () => void }) {
  const { t } = useI18n();
  return (
    <FormDialog
      title={`${point.serial}. ${point.point}`}
      onClose={onClose}
      initial={{
        status: point.status,
        action_taken: point.action_taken ?? "",
        compliance_date: point.compliance_date ?? "",
      }}
      fields={[
        {
          key: "status",
          label: t("status"),
          type: "select",
          required: true,
          options: [
            { value: "open", label: t("pointOpen") },
            { value: "in_progress", label: t("pointInProgress") },
            { value: "complied", label: t("pointComplied") },
          ],
        },
        { key: "compliance_date", label: t("complianceDate"), type: "date" },
        { key: "action_taken", label: t("actionTaken"), type: "textarea" },
      ]}
      onSubmit={async (v) => {
        await api(`/school/inspection-points/${point.id}`, {
          method: "PATCH",
          body: { ...v, expected_version: point.version },
        });
        onSaved();
      }}
    />
  );
}

function InspectionDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const { t } = useI18n();
  const { can } = useSession();
  const qc = useQueryClient();
  const [edit, setEdit] = useState<Point | null>(null);
  const [adding, setAdding] = useState(false);
  const q = useQuery({
    queryKey: ["inspection", id],
    queryFn: () => api<{ inspection: Inspection; points: Point[] }>(`/school/inspections/${id}`),
  });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["inspection", id] });
    qc.invalidateQueries({ queryKey: ["inspections"] });
  };
  const ins = q.data?.inspection;
  return (
    <>
      <Dialog open onClose={onClose} title={ins ? `${fmtDate(ins.visit_date)} — ${ins.officer_name}` : t("inspectionsTab")} wide>
        {!q.data ? (
          <Spinner />
        ) : (
          <div className="flex flex-col gap-4">
            <div className="text-sm">
              {ins!.designation && <div className="text-muted">{ins!.designation}</div>}
              {ins!.remarks && <p className="mt-2 whitespace-pre-wrap">{ins!.remarks}</p>}
            </div>
            {can("register.write") && (
              <div>
                <Button size="sm" variant="secondary" onClick={() => setAdding(true)}>
                  <Plus size={14} /> {t("addPoint")}
                </Button>
              </div>
            )}
            <table className="w-full text-sm">
              <thead className={THEAD}>
                <tr>
                  <Th>#</Th>
                  <Th>{t("compliancePoints")}</Th>
                  <Th>{t("status")}</Th>
                  <Th>{t("actionTaken")}</Th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {q.data.points.map((p) => (
                  <tr
                    key={p.id}
                    className={can("register.write") ? "cursor-pointer hover:bg-surface-2" : ""}
                    onClick={() => can("register.write") && setEdit(p)}
                  >
                    <Td className="tabular">{p.serial}</Td>
                    <Td>{p.point}</Td>
                    <Td>
                      <StatusBadge status={p.status} />
                    </Td>
                    <Td>
                      {p.action_taken}
                      {p.compliance_date && <div className="text-xs text-muted">{fmtDate(p.compliance_date)}</div>}
                    </Td>
                  </tr>
                ))}
              </tbody>
            </table>
            {q.data.points.length === 0 && <Empty>{t("noData")}</Empty>}
          </div>
        )}
      </Dialog>
      {edit && <PointDialog key={edit.id} point={edit} onClose={() => setEdit(null)} onSaved={refresh} />}
      {adding && (
        <FormDialog
          title={t("addPoint")}
          onClose={() => setAdding(false)}
          fields={[{ key: "point", label: t("compliancePoints"), type: "textarea", required: true }]}
          onSubmit={async (v) => {
            await api(`/school/inspections/${id}/points`, { method: "POST", body: v });
            refresh();
          }}
        />
      )}
    </>
  );
}

export function InspectionRegister({ schoolId }: { schoolId: string }) {
  const { t } = useI18n();
  const { can } = useSession();
  const qc = useQueryClient();
  const [view, setView] = useState<"visits" | "open">("visits");
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [edit, setEdit] = useState<Point | null>(null);
  const visits = useQuery({
    queryKey: ["inspections", schoolId],
    queryFn: () => api<Inspection[]>("/school/inspections", { query: { school_id: schoolId } }),
    enabled: view === "visits",
  });
  const openPoints = useQuery({
    queryKey: ["inspections", schoolId, "open"],
    queryFn: () => api<Point[]>("/school/inspections/open-points", { query: { school_id: schoolId } }),
    enabled: view === "open",
  });
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2 border-b border-border p-4">
        <Tabs
          tabs={[
            { id: "visits", label: t("inspectionsTab") },
            { id: "open", label: t("openPoints") },
          ]}
          value={view}
          onChange={setView}
        />
        <span className="flex-1" />
        <ExportButton
          path="/school/inspections/export"
          query={{ school_id: schoolId, open_only: String(view === "open") }}
          filename="inspection-register.xlsx"
        />
        {can("register.write") && (
          <Button onClick={() => setAdding(true)}>
            <Plus size={16} /> {t("addInspection")}
          </Button>
        )}
      </div>
      <div className="overflow-x-auto">
        {view === "visits" ? (
          <table className="w-full text-sm">
            <thead className={THEAD}>
              <tr>
                <Th>{t("visitDate")}</Th>
                <Th>{t("officer")}</Th>
                <Th>{t("designation")}</Th>
                <Th right>{t("compliancePoints")}</Th>
                <Th right>{t("openPoints")}</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {(visits.data ?? []).map((i) => (
                <tr key={i.id} className="cursor-pointer hover:bg-surface-2" onClick={() => setOpen(i.id)}>
                  <Td>{fmtDate(i.visit_date)}</Td>
                  <Td>{i.officer_name}</Td>
                  <Td>{i.designation}</Td>
                  <Td right>{i.points_total}</Td>
                  <Td right className={i.points_open ? "text-danger" : ""}>
                    {i.points_open}
                  </Td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <table className="w-full text-sm">
            <thead className={THEAD}>
              <tr>
                <Th>{t("visitDate")}</Th>
                <Th>{t("officer")}</Th>
                <Th>#</Th>
                <Th>{t("compliancePoints")}</Th>
                <Th>{t("status")}</Th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {(openPoints.data ?? []).map((p) => (
                <tr
                  key={p.id}
                  className={can("register.write") ? "cursor-pointer hover:bg-surface-2" : ""}
                  onClick={() => can("register.write") && setEdit(p)}
                >
                  <Td>{fmtDate(p.visit_date)}</Td>
                  <Td>{p.officer_name}</Td>
                  <Td className="tabular">{p.serial}</Td>
                  <Td>{p.point}</Td>
                  <Td>
                      <StatusBadge status={p.status} />
                    </Td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {(view === "visits" ? visits : openPoints).isLoading && (
          <Empty>
            <Spinner />
          </Empty>
        )}
        {(view === "visits" ? visits.data : openPoints.data)?.length === 0 && <Empty>{t("noData")}</Empty>}
      </div>
      {adding && (
        <FormDialog
          title={t("addInspection")}
          onClose={() => setAdding(false)}
          fields={[
            { key: "visit_date", label: t("visitDate"), type: "date", required: true },
            { key: "officer_name", label: t("officer"), required: true },
            { key: "designation", label: t("designation") },
            { key: "purpose", label: t("purpose") },
            { key: "remarks", label: t("remarks"), type: "textarea" },
            { key: "points", label: t("compliancePoints"), type: "textarea", hint: t("onePerLine") },
          ]}
          onSubmit={async (v) => {
            const points = (v.points ?? "").split("\n").map((x) => x.trim()).filter(Boolean);
            await api("/school/inspections", {
              method: "POST",
              body: { ...v, points, id: crypto.randomUUID(), school_id: schoolId },
            });
            qc.invalidateQueries({ queryKey: ["inspections"] });
          }}
        />
      )}
      {open && <InspectionDetail id={open} onClose={() => setOpen(null)} />}
      {edit && (
        <PointDialog
          key={edit.id}
          point={edit}
          onClose={() => setEdit(null)}
          onSaved={() => qc.invalidateQueries({ queryKey: ["inspections"] })}
        />
      )}
    </Card>
  );
}
