"use client";

import {
  BookCheck,
  BookOpenText,
  ClipboardCheck,
  ClipboardList,
  Copy,
  FileQuestion,
  Files,
  Layers,
  ListChecks,
  NotebookPen,
  ScrollText,
  type LucideIcon,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { useI18n } from "@/i18n/provider";
import type { ContentType } from "@/lib/types";
import { cn } from "@/lib/utils";

export const CONTENT_TYPE_META: Record<ContentType, { icon: LucideIcon; group: "assessment" | "solutions" | "simple" }> = {
  exam: { icon: FileQuestion, group: "assessment" },
  quiz: { icon: ListChecks, group: "assessment" },
  homework: { icon: NotebookPen, group: "assessment" },
  practice_set: { icon: ClipboardList, group: "assessment" },
  exam_versions: { icon: Copy, group: "assessment" },
  solutions: { icon: BookCheck, group: "solutions" },
  rubric: { icon: ClipboardCheck, group: "solutions" },
  study_guide: { icon: BookOpenText, group: "simple" },
  lecture_summary: { icon: ScrollText, group: "simple" },
  flashcards: { icon: Layers, group: "simple" },
  glossary: { icon: Files, group: "simple" },
};

export const LANGUAGES: Record<string, string> = {
  en: "English",
  de: "Deutsch",
  fr: "Français",
  es: "Español",
  it: "Italiano",
  pt: "Português",
  nl: "Nederlands",
  pl: "Polski",
  sv: "Svenska",
  tr: "Türkçe",
  ru: "Русский",
  zh: "中文",
  ja: "日本語",
  ar: "العربية",
};

export function LanguageBadge({ code, className }: { code: string | null | undefined; className?: string }) {
  if (!code) return null;
  return (
    <Badge variant="outline" className={cn("font-mono text-[10px] uppercase", className)} title={LANGUAGES[code] ?? code}>
      {code}
    </Badge>
  );
}

const STATUS_STYLE: Record<string, string> = {
  ready: "bg-success/15 text-success border-success/30",
  succeeded: "bg-success/15 text-success border-success/30",
  processing: "bg-primary/10 text-primary border-primary/30",
  running: "bg-primary/10 text-primary border-primary/30",
  pending: "bg-muted text-muted-foreground",
  queued: "bg-muted text-muted-foreground",
  failed: "bg-destructive/10 text-destructive border-destructive/30",
  cancelled: "bg-muted text-muted-foreground",
};

export function StatusBadge({ status, label }: { status: string; label?: string }) {
  return (
    <Badge variant="outline" className={cn("gap-1.5", STATUS_STYLE[status])}>
      {(status === "processing" || status === "running") && (
        <span className="size-1.5 animate-pulse rounded-full bg-current" />
      )}
      {label ?? status}
    </Badge>
  );
}

const DIFF_STYLE = {
  easy: "bg-chart-1/15 text-[color:var(--chart-1)] border-[color:var(--chart-1)]/30",
  medium: "bg-chart-2/20 text-amber-700 border-amber-500/30 dark:text-amber-300",
  hard: "bg-chart-3/15 text-[color:var(--chart-3)] border-[color:var(--chart-3)]/30",
} as const;

export function DifficultyBadge({ value }: { value: string }) {
  const { tx } = useI18n();
  return (
    <Badge variant="outline" className={cn(DIFF_STYLE[value as keyof typeof DIFF_STYLE])}>
      {tx(`difficulty.${value}`, value)}
    </Badge>
  );
}

export function EmptyState({ icon: Icon, title, subtitle, action }: {
  icon: LucideIcon;
  title: string;
  subtitle?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed bg-card/50 px-6 py-14 text-center">
      <div className="mb-4 flex size-12 items-center justify-center rounded-full bg-primary/10 text-primary">
        <Icon className="size-6" />
      </div>
      <h3 className="font-medium">{title}</h3>
      {subtitle && <p className="mt-1 max-w-sm text-sm text-muted-foreground">{subtitle}</p>}
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function timeAgo(iso: string, locale: string): string {
  const diff = (Date.now() - new Date(iso).getTime()) / 1000;
  const rtf = new Intl.RelativeTimeFormat(locale, { numeric: "auto" });
  if (diff < 60) return rtf.format(-Math.round(diff), "second");
  if (diff < 3600) return rtf.format(-Math.round(diff / 60), "minute");
  if (diff < 86400) return rtf.format(-Math.round(diff / 3600), "hour");
  return rtf.format(-Math.round(diff / 86400), "day");
}
