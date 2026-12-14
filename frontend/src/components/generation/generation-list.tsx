"use client";

import { Layers, Sparkles } from "lucide-react";
import Link from "next/link";

import { CONTENT_TYPE_META, EmptyState, LanguageBadge, StatusBadge, timeAgo } from "@/components/bits";
import { useI18n } from "@/i18n/provider";
import type { Generation } from "@/lib/types";

export function GenerationList({ generations }: { generations: Generation[] }) {
  const { t, tx, locale } = useI18n();
  if (generations.length === 0) return <EmptyState icon={Layers} title={t("course.noGenerations")} />;
  return (
    <div className="divide-y rounded-xl border bg-card">
      {generations.map((g) => {
        const Icon = CONTENT_TYPE_META[g.content_type]?.icon ?? Sparkles;
        return (
          <Link key={g.id} href={`/generations/${g.id}`} className="flex items-center gap-3 px-4 py-3 hover:bg-muted/50">
            <div className="flex size-9 items-center justify-center rounded-md bg-primary/10 text-primary">
              <Icon className="size-4" />
            </div>
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm font-medium">{g.title}</div>
              <div className="text-xs text-muted-foreground">
                {tx(`types.${g.content_type}.label`)} · {g.item_count} {t("common.items")} · {timeAgo(g.created_at, locale)}
              </div>
            </div>
            <LanguageBadge code={g.language} />
            <StatusBadge status={g.status} />
          </Link>
        );
      })}
    </div>
  );
}
