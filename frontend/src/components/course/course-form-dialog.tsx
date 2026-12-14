"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { LANGUAGES } from "@/components/bits";
import { SimpleSelect } from "@/components/simple-select";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { useI18n } from "@/i18n/provider";
import { api } from "@/lib/api";
import { qk } from "@/lib/queries";
import type { Course } from "@/lib/types";

export function CourseFormDialog({
  open,
  onOpenChange,
  course,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  course?: Course;
}) {
  const { t, locale } = useI18n();
  const qc = useQueryClient();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [language, setLanguage] = useState(course?.language ?? locale);

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const body = {
      title: String(f.get("title") ?? ""),
      code: String(f.get("code") ?? ""),
      term: String(f.get("term") ?? ""),
      description: String(f.get("description") ?? ""),
      language,
    };
    setBusy(true);
    try {
      const saved = course
        ? await api<Course>(`/courses/${course.id}`, { method: "PATCH", json: body })
        : await api<Course>("/courses", { method: "POST", json: body });
      await qc.invalidateQueries({ queryKey: qk.courses });
      qc.setQueryData(qk.course(saved.id), saved);
      onOpenChange(false);
      if (!course) router.push(`/courses/${saved.id}`);
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <form onSubmit={submit} className="space-y-4">
          <DialogHeader>
            <DialogTitle>{course ? t("courses.edit") : t("courses.new")}</DialogTitle>
            <DialogDescription>{t("courses.subtitle")}</DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="c-title">{t("courses.courseTitle")}</Label>
            <Input id="c-title" name="title" required defaultValue={course?.title} placeholder="Machine Learning" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5">
              <Label htmlFor="c-code">{t("courses.code")}</Label>
              <Input id="c-code" name="code" defaultValue={course?.code} placeholder="CS 4780" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="c-term">{t("courses.term")}</Label>
              <Input id="c-term" name="term" defaultValue={course?.term} placeholder="WS 2026/27" />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="c-lang">{t("courses.language")}</Label>
            <SimpleSelect
              id="c-lang"
              value={language}
              onChange={setLanguage}
              options={Object.entries(LANGUAGES).map(([value, label]) => ({ value, label }))}
            />
            <p className="text-xs text-muted-foreground">{t("courses.languageHint")}</p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="c-desc">{t("courses.description")}</Label>
            <Textarea id="c-desc" name="description" rows={3} defaultValue={course?.description} />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              {t("common.cancel")}
            </Button>
            <Button type="submit" disabled={busy}>
              {busy && <Loader2 className="animate-spin" />}
              {course ? t("common.save") : t("common.create")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
