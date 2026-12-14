"use client";

import { useQueryClient } from "@tanstack/react-query";
import { FileUp, Loader2 } from "lucide-react";
import { useRef, useState } from "react";
import { toast } from "sonner";

import { Progress } from "@/components/ui/progress";
import { useI18n } from "@/i18n/provider";
import { uploadWithProgress } from "@/lib/api";
import { qk } from "@/lib/queries";
import type { Lecture } from "@/lib/types";
import { cn } from "@/lib/utils";

const MAX_MB = 60;

export function LectureUpload({ courseId }: { courseId: string }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [drag, setDrag] = useState(false);
  const [current, setCurrent] = useState<{ name: string; pct: number } | null>(null);

  async function handle(files: FileList | File[]) {
    const list = Array.from(files).filter((f) => {
      if (!f.name.toLowerCase().endsWith(".pdf")) {
        toast.error(`${f.name}: PDF only`);
        return false;
      }
      if (f.size > MAX_MB * 1024 * 1024) {
        toast.error(`${f.name}: > ${MAX_MB} MB`);
        return false;
      }
      return true;
    });
    for (const file of list) {
      setCurrent({ name: file.name, pct: 0 });
      const form = new FormData();
      form.append("file", file);
      try {
        const res = await uploadWithProgress<{ lecture: Lecture; duplicate: boolean }>(
          `/courses/${courseId}/lectures`,
          form,
          (pct) => setCurrent({ name: file.name, pct }),
        );
        if (res.duplicate) toast.info(t("course.duplicate", { name: file.name }));
        await qc.invalidateQueries({ queryKey: qk.lectures(courseId) });
      } catch (err) {
        toast.error(`${file.name}: ${(err as Error).message}`);
      }
    }
    setCurrent(null);
    qc.invalidateQueries({ queryKey: qk.courses });
  }

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => !current && input.current?.click()}
      onKeyDown={(e) => e.key === "Enter" && input.current?.click()}
      onDragOver={(e) => {
        e.preventDefault();
        setDrag(true);
      }}
      onDragLeave={() => setDrag(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDrag(false);
        if (e.dataTransfer.files.length) handle(e.dataTransfer.files);
      }}
      className={cn(
        "flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-8 text-center transition-colors",
        drag ? "border-primary bg-primary/5" : "border-border hover:border-primary/50 hover:bg-muted/40",
      )}
    >
      <input
        ref={input}
        type="file"
        accept="application/pdf,.pdf"
        multiple
        hidden
        onChange={(e) => e.target.files && handle(e.target.files)}
      />
      {current ? (
        <div className="w-full max-w-sm space-y-2">
          <div className="flex items-center justify-center gap-2 text-sm">
            <Loader2 className="size-4 animate-spin" /> {t("course.uploading", { name: current.name, pct: current.pct })}
          </div>
          <Progress value={current.pct} />
        </div>
      ) : (
        <>
          <div className="mb-3 flex size-11 items-center justify-center rounded-full bg-primary/10 text-primary">
            <FileUp className="size-5" />
          </div>
          <div className="text-sm font-medium">{t("course.uploadTitle")}</div>
          <div className="mt-1 text-xs text-muted-foreground">{t("course.uploadHint", { mb: MAX_MB })}</div>
        </>
      )}
    </div>
  );
}
