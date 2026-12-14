"use client";

import { Check, CircleDashed, Loader2, X } from "lucide-react";

import { Progress } from "@/components/ui/progress";
import type { Job } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Live step-by-step progress of a background job ("Planning… Generating 4/10… Validating…"). */
export function JobSteps({ job, compact = false }: { job: Job; compact?: boolean }) {
  const pct = Math.round((job.progress ?? 0) * 100);
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3">
        <Progress value={pct} className="flex-1" />
        <span className="w-10 text-right text-xs tabular-nums text-muted-foreground">{pct}%</span>
      </div>
      {job.message && <p className="text-sm text-muted-foreground">{job.message}</p>}
      {!compact && job.steps.length > 0 && (
        <ol className="grid gap-1.5 sm:grid-cols-2">
          {job.steps.map((s) => (
            <li
              key={s.key}
              className={cn(
                "flex items-center gap-2.5 rounded-md border px-3 py-2 text-sm",
                s.status === "running" && "border-primary/40 bg-primary/5",
                s.status === "failed" && "border-destructive/40 bg-destructive/5",
                (s.status === "pending" || s.status === "skipped") && "text-muted-foreground",
              )}
            >
              <StepIcon status={s.status} />
              <span className="flex-1 truncate">{s.label}</span>
              {s.detail && <span className="truncate text-xs text-muted-foreground">{s.detail}</span>}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

function StepIcon({ status }: { status: string }) {
  if (status === "done") return <Check className="size-4 shrink-0 text-success" />;
  if (status === "running") return <Loader2 className="size-4 shrink-0 animate-spin text-primary" />;
  if (status === "failed") return <X className="size-4 shrink-0 text-destructive" />;
  if (status === "skipped") return <span className="size-4 shrink-0 text-center text-xs">–</span>;
  return <CircleDashed className="size-4 shrink-0 text-muted-foreground/50" />;
}
