"use client";

import { BookMarked, ExternalLink } from "lucide-react";

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { useI18n } from "@/i18n/provider";
import { lectureFileUrl } from "@/lib/api";
import type { Citation } from "@/lib/types";

/** Source chips: lecture + page; click to see the excerpt and open the PDF at that page. */
export function Citations({ citations }: { citations: Citation[] }) {
  const { t } = useI18n();
  if (!citations?.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="text-xs font-medium text-muted-foreground">{t("review.sources")}:</span>
      {citations.map((c, i) => {
        const pages = c.page_start === c.page_end ? `${c.page_start}` : `${c.page_start}–${c.page_end}`;
        return (
          <Popover key={`${c.chunk_id}-${i}`}>
            <PopoverTrigger className="inline-flex items-center gap-1 rounded-md border bg-background px-2 py-0.5 text-xs transition-colors hover:border-primary/50 hover:bg-primary/5">
              <BookMarked className="size-3 text-primary" />
              <span className="max-w-[14rem] truncate">{c.lecture_title}</span>
              <span className="text-muted-foreground">
                {t("common.page")} {pages}
              </span>
            </PopoverTrigger>
            <PopoverContent className="w-96 space-y-2">
              <div className="text-sm font-medium">
                {c.lecture_title} · {t("common.page")} {pages}
              </div>
              {c.section && <div className="text-xs text-muted-foreground">{c.section}</div>}
              <blockquote className="max-h-48 overflow-auto border-l-2 border-primary/40 pl-3 text-xs leading-relaxed text-muted-foreground">
                {c.excerpt}
              </blockquote>
              <a
                href={lectureFileUrl(c.lecture_id, c.page_start)}
                target="_blank"
                rel="noopener"
                className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
              >
                <ExternalLink className="size-3" /> PDF · {t("common.page")} {c.page_start}
              </a>
            </PopoverContent>
          </Popover>
        );
      })}
    </div>
  );
}
