"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Search, Trash2, Users } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { errorText, useToast } from "@/components/providers";
import { Badge, Button, Card, CardHeader, Empty, Input, PageHeader, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { pick, useI18n } from "@/lib/i18n";
import type { SavedReport } from "@/lib/reports";
import { useSession } from "@/lib/session";

type Hit = { entity: string; id: string; title_en: string; title_gu: string | null; subtitle: string };

const HIT_LINK: Record<string, (id: string) => string> = {
  employee: (id) => `/employees/view/?id=${id}`,
  report_definition: (id) => `/reports/builder/?id=${id}`,
  form_definition: () => `/forms/`,
  school: () => `/settings/`,
};

function UniversalSearch() {
  const { t, lang } = useI18n();
  const [q, setQ] = useState("");
  const term = q.trim();
  const hits = useQuery<{ results: Hit[] }>({
    queryKey: ["universal-search", term],
    queryFn: () => api("/reports/search", { query: { q: term } }),
    enabled: term.length >= 2,
  });
  return (
    <Card className="mb-6">
      <div className="flex items-center gap-2 px-5 py-3">
        <Search size={16} className="text-muted" />
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("universalSearch")} aria-label={t("search")} />
      </div>
      {term.length >= 2 && (
        <ul className="border-t border-border text-sm">
          {hits.isLoading ? (
            <li className="px-5 py-3">
              <Spinner />
            </li>
          ) : !hits.data?.results.length ? (
            <li className="px-5 py-3 text-muted">{t("noData")}</li>
          ) : (
            hits.data.results.map((h) => (
              <li key={`${h.entity}-${h.id}`} className="border-t border-border px-5 py-2 first:border-0">
                <Link href={(HIT_LINK[h.entity] ?? (() => "#"))(h.id)} className="flex items-center gap-3 hover:underline">
                  <Badge>{h.entity.replace("_definition", "")}</Badge>
                  <span className="font-medium">{pick(h, "title", lang)}</span>
                  <span className="text-xs text-muted">{h.subtitle}</span>
                </Link>
              </li>
            ))
          )}
        </ul>
      )}
    </Card>
  );
}

export default function ReportsPage() {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const toast = useToast();
  const qc = useQueryClient();
  const saved = useQuery<SavedReport[]>({ queryKey: ["reports-saved"], queryFn: () => api("/reports/saved") });
  const remove = useMutation({
    mutationFn: (id: string) => api(`/reports/saved/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["reports-saved"] }),
    onError: (e) => toast(errorText(e), "danger"),
  });
  return (
    <div>
      <PageHeader
        title={t("reports")}
        actions={
          can("report.design") && (
            <Link href="/reports/builder/">
              <Button>
                <Plus size={16} /> {t("newReport")}
              </Button>
            </Link>
          )
        }
      />
      <UniversalSearch />
      <Card>
        <CardHeader title={t("savedReports")} />
        {saved.isLoading ? (
          <Empty>
            <Spinner />
          </Empty>
        ) : !saved.data?.length ? (
          <Empty>{t("noData")}</Empty>
        ) : (
          <table className="w-full text-sm">
            <tbody>
              {saved.data.map((r) => (
                <tr key={r.id} className="border-t border-border first:border-0" data-testid="saved-report">
                  <td className="px-5 py-2">
                    <Link href={`/reports/builder/?id=${r.id}`} className="font-medium hover:underline">
                      {pick(r, "name", lang)}
                    </Link>
                    {r.description && <div className="text-xs text-muted">{r.description}</div>}
                  </td>
                  <td className="px-2 text-muted">{r.entity}</td>
                  <td className="px-2">
                    {r.shared ? (
                      <Badge tone="info">
                        <Users size={12} className="mr-1" />
                        {t("sharedReport")}
                      </Badge>
                    ) : (
                      <Badge>{t("privateReport")}</Badge>
                    )}
                  </td>
                  <td className="px-5 text-right">
                    {r.is_mine && can("report.design") && (
                      <Button
                        size="sm"
                        variant="ghost"
                        aria-label={t("delete")}
                        onClick={() => confirm(t("delete") + "?") && remove.mutate(r.id)}
                      >
                        <Trash2 size={14} />
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
