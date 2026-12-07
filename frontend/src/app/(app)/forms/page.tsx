"use client";

import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import Link from "next/link";

import { Badge, Button, Card, Empty, PageHeader, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { fmtDate } from "@/lib/employee-fields";
import { pick, useI18n } from "@/lib/i18n";
import { useSession } from "@/lib/session";

type FormRec = { id: string; key: string; title_en: string; title_gu: string | null; status: string; version: number; updated_at: string; definition: { fields: unknown[] } };

export default function FormsPage() {
  const { t, lang } = useI18n();
  const { can } = useSession();
  const forms = useQuery<{ items: FormRec[] }>({ queryKey: ["form-definitions"], queryFn: () => api("/data/form-definitions", { query: { limit: 200 } }) });
  return (
    <>
      <PageHeader
        title={t("forms")}
        actions={
          can("form.design") && (
            <Link href="/forms/builder/">
              <Button>
                <Plus size={16} /> {t("newForm")}
              </Button>
            </Link>
          )
        }
      />
      <Card>
        {forms.isLoading ? (
          <Empty>
            <Spinner />
          </Empty>
        ) : !forms.data?.items.length ? (
          <Empty>{t("noData")}</Empty>
        ) : (
          <ul className="divide-y divide-border">
            {forms.data.items.map((f) => (
              <li key={f.id} className="flex items-center justify-between gap-4 px-5 py-3">
                <div>
                  <div className="font-medium">{pick(f, "title", lang)}</div>
                  <div className="text-xs text-muted">
                    <code>{f.key}</code> · {f.definition?.fields?.length ?? 0} fields · {t("version")} {f.version} · {fmtDate(f.updated_at)}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <Badge tone={f.status === "published" ? "success" : "neutral"}>{f.status}</Badge>
                  <Link href={`/forms/builder/?id=${f.id}`}>
                    <Button size="sm" variant="secondary">
                      {t("openBuilder")}
                    </Button>
                  </Link>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}
