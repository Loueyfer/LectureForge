"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ChevronRight, ExternalLink, FileText, MoreHorizontal, RefreshCw, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { formatBytes, LanguageBadge, StatusBadge } from "@/components/bits";
import { ConfirmDialog } from "@/components/confirm";
import { JobSteps } from "@/components/job-progress";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useI18n } from "@/i18n/provider";
import { api, lectureFileUrl } from "@/lib/api";
import { qk, useJob, useTopics } from "@/lib/queries";
import type { Lecture } from "@/lib/types";
import { cn } from "@/lib/utils";

export function LectureList({ lectures, courseId }: { lectures: Lecture[]; courseId: string }) {
  return (
    <div className="divide-y rounded-xl border bg-card">
      {lectures.map((l) => (
        <LectureRow key={l.id} lecture={l} courseId={courseId} />
      ))}
    </div>
  );
}

function LectureRow({ lecture, courseId }: { lecture: Lecture; courseId: string }) {
  const { t, tx } = useI18n();
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const busy = lecture.status === "pending" || lecture.status === "processing";
  const job = useJob(busy ? lecture.job_id : null);
  const topics = useTopics(lecture.id, open && lecture.status === "ready");
  const meta = lecture.meta as { chunks?: number; vision_regions?: number };

  async function reprocess() {
    await api(`/lectures/${lecture.id}/reprocess`, { method: "POST" }).catch((e) => toast.error(e.message));
    qc.invalidateQueries({ queryKey: qk.lectures(courseId) });
  }
  async function remove() {
    await api(`/lectures/${lecture.id}`, { method: "DELETE" }).catch((e) => toast.error(e.message));
    qc.invalidateQueries({ queryKey: qk.lectures(courseId) });
    qc.invalidateQueries({ queryKey: qk.courses });
  }

  return (
    <div className="px-4 py-3">
      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          className="flex min-w-0 flex-1 items-center gap-3 text-left"
          disabled={lecture.status !== "ready"}
        >
          <ChevronRight
            className={cn("size-4 shrink-0 text-muted-foreground transition-transform", open && "rotate-90",
              lecture.status !== "ready" && "opacity-0")}
          />
          <div className="flex size-9 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary">
            <FileText className="size-4" />
          </div>
          <div className="min-w-0">
            <div className="truncate text-sm font-medium">{lecture.title}</div>
            <div className="truncate text-xs text-muted-foreground">
              {lecture.filename} · {formatBytes(lecture.file_size)}
              {lecture.status === "ready" &&
                ` · ${t("course.meta", { pages: lecture.page_count, chunks: meta.chunks ?? 0, vision: meta.vision_regions ?? 0 })}`}
            </div>
          </div>
        </button>
        <LanguageBadge code={lecture.language} />
        <StatusBadge status={lecture.status} label={tx(`course.status.${lecture.status}`)} />
        <DropdownMenu>
          <DropdownMenuTrigger render={<Button variant="ghost" size="icon-sm" aria-label={t("common.actions")} />}>
            <MoreHorizontal />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onClick={() => window.open(lectureFileUrl(lecture.id), "_blank", "noopener")}>
              <ExternalLink /> {t("course.viewPdf")}
            </DropdownMenuItem>
            <DropdownMenuItem onClick={reprocess} disabled={busy}>
              <RefreshCw /> {t("course.reprocess")}
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem variant="destructive" onClick={() => setConfirm(true)}>
              <Trash2 /> {t("common.delete")}
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      {busy && job.data && (
        <div className="mt-3 pl-[4.25rem]">
          <JobSteps job={job.data} compact />
        </div>
      )}
      {lecture.status === "failed" && lecture.error && (
        <p className="mt-2 pl-[4.25rem] text-xs text-destructive">{lecture.error}</p>
      )}
      {open && (
        <div className="mt-3 pl-[4.25rem]">
          <div className="mb-1.5 text-xs font-medium uppercase tracking-wide text-muted-foreground">{t("course.topics")}</div>
          <div className="flex flex-wrap gap-1.5">
            {topics.data?.map((tp) => (
              <a
                key={tp.id}
                href={lectureFileUrl(lecture.id, tp.page_start)}
                target="_blank"
                rel="noopener"
                title={tp.summary}
                className="rounded-md border bg-muted/50 px-2 py-1 text-xs hover:border-primary/40 hover:bg-primary/5"
              >
                {tp.name} <span className="text-muted-foreground">· {t("common.page")} {tp.page_start}</span>
              </a>
            ))}
          </div>
        </div>
      )}
      <ConfirmDialog open={confirm} onOpenChange={setConfirm} onConfirm={remove} title={`${t("common.delete")} „${lecture.title}“?`} />
    </div>
  );
}
