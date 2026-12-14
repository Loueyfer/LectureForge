"use client";

import { CircleCheck, CircleDashed, CircleDot, Map as MapIcon } from "lucide-react";

import { EmptyState, LanguageBadge } from "@/components/bits";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/i18n/provider";
import type { Coverage } from "@/lib/types";
import { cn } from "@/lib/utils";

const STYLE = {
  covered: { cls: "border-success/40 bg-success/10 text-foreground", icon: CircleCheck, iconCls: "text-success" },
  partial: { cls: "border-warning/50 bg-warning/15 text-foreground", icon: CircleDot, iconCls: "text-amber-600" },
  missed: { cls: "border-dashed border-border bg-muted/40 text-muted-foreground", icon: CircleDashed, iconCls: "text-muted-foreground" },
} as const;

export function CoverageMap({ data, loading, subtitle }: { data?: Coverage; loading?: boolean; subtitle?: string }) {
  const { t } = useI18n();
  if (loading) return <Skeleton className="h-64" />;
  if (!data || data.summary.total === 0)
    return <EmptyState icon={MapIcon} title={t("coverage.noTopics")} />;
  const s = data.summary;
  const pct = Math.round(s.coverage * 100);
  return (
    <div className="space-y-5">
      <Card>
        <CardContent className="flex flex-col gap-5 sm:flex-row sm:items-center">
          <div className="relative size-24 shrink-0">
            <svg viewBox="0 0 36 36" className="size-24 -rotate-90">
              <circle cx="18" cy="18" r="15.9" fill="none" className="stroke-muted" strokeWidth="3.2" />
              <circle
                cx="18" cy="18" r="15.9" fill="none" strokeWidth="3.2" strokeLinecap="round"
                className="stroke-primary transition-all"
                strokeDasharray={`${pct} 100`}
              />
            </svg>
            <div className="absolute inset-0 flex flex-col items-center justify-center">
              <span className="text-xl font-semibold tabular-nums">{pct}%</span>
            </div>
          </div>
          <div className="flex-1 space-y-1">
            <div className="font-medium">{t("coverage.overall")}</div>
            <p className="text-sm text-muted-foreground">{subtitle ?? t("coverage.subtitle")}</p>
            <div className="flex flex-wrap gap-4 pt-2 text-sm">
              <Legend kind="covered" n={s.covered} label={t("coverage.covered")} />
              <Legend kind="partial" n={s.partial} label={t("coverage.partial")} />
              <Legend kind="missed" n={s.missed} label={t("coverage.missed")} />
            </div>
          </div>
        </CardContent>
      </Card>
      {data.lectures.map((lec) => (
        <Card key={lec.id}>
          <CardHeader className="pb-0">
            <CardTitle className="flex items-center gap-2 text-base">
              {lec.title} <LanguageBadge code={lec.language} />
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {lec.topics.map((topic) => {
                const st = STYLE[topic.status];
                const Icon = st.icon;
                return (
                  <Popover key={topic.id}>
                    <PopoverTrigger
                      className={cn("flex items-start gap-2.5 rounded-lg border px-3 py-2.5 text-left text-sm transition-colors hover:brightness-95", st.cls)}
                    >
                      <Icon className={cn("mt-0.5 size-4 shrink-0", st.iconCls)} />
                      <div className="min-w-0">
                        <div className="font-medium leading-snug">{topic.name}</div>
                        <div className="text-xs text-muted-foreground">
                          {t("common.page")} {topic.page_start}
                          {topic.page_end !== topic.page_start && `–${topic.page_end}`}
                        </div>
                      </div>
                    </PopoverTrigger>
                    <PopoverContent className="w-80 space-y-2 text-sm">
                      <div className="font-medium">{topic.name}</div>
                      {topic.summary && <p className="text-muted-foreground">{topic.summary}</p>}
                      {topic.items.length > 0 && (
                        <div>
                          <div className="mb-1 text-xs font-medium uppercase text-muted-foreground">{t("coverage.items")}</div>
                          <ul className="space-y-1">
                            {topic.items.map((it) => (
                              <li key={it.id} className="rounded bg-muted px-2 py-1 text-xs">
                                <span className="font-semibold">#{it.position}</span> {it.question}
                                <span className="ml-1 text-muted-foreground">({Math.round(it.similarity * 100)}%)</span>
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </PopoverContent>
                  </Popover>
                );
              })}
            </div>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function Legend({ kind, n, label }: { kind: keyof typeof STYLE; n: number; label: string }) {
  const Icon = STYLE[kind].icon;
  return (
    <span className="flex items-center gap-1.5">
      <Icon className={cn("size-4", STYLE[kind].iconCls)} />
      <span className="font-semibold tabular-nums">{n}</span> {label}
    </span>
  );
}
