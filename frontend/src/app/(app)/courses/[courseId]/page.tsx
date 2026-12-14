"use client";

import { useQueryClient } from "@tanstack/react-query";
import { FileStack, Pencil, Sparkles, Trash2 } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { PageHeader } from "@/components/app-shell";
import { EmptyState, LanguageBadge, LANGUAGES } from "@/components/bits";
import { ConfirmDialog } from "@/components/confirm";
import { CourseFormDialog } from "@/components/course/course-form-dialog";
import { LectureList } from "@/components/course/lecture-list";
import { LectureUpload } from "@/components/course/lecture-upload";
import { CoverageMap } from "@/components/coverage-map";
import { GenerationList } from "@/components/generation/generation-list";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useI18n } from "@/i18n/provider";
import { api } from "@/lib/api";
import { qk, useCourse, useCourseCoverage, useGenerations, useLectures } from "@/lib/queries";

export default function CoursePage() {
  const { courseId } = useParams<{ courseId: string }>();
  const { t } = useI18n();
  const router = useRouter();
  const qc = useQueryClient();
  const course = useCourse(courseId);
  const lectures = useLectures(courseId);
  const gens = useGenerations(courseId);
  const [tab, setTab] = useState<string>("lectures");
  const coverage = useCourseCoverage(courseId, tab === "coverage");
  const [edit, setEdit] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const readyCount = lectures.data?.filter((l) => l.status === "ready").length ?? 0;

  if (course.isLoading) return <Skeleton className="h-40" />;
  if (!course.data) return null;
  const c = course.data;

  async function remove() {
    await api(`/courses/${courseId}`, { method: "DELETE" }).catch((e) => toast.error(e.message));
    qc.invalidateQueries({ queryKey: qk.courses });
    router.replace("/courses");
  }

  return (
    <>
      <PageHeader
        eyebrow={
          <Link href="/courses" className="hover:text-foreground">
            {t("nav.courses")}
          </Link>
        }
        title={
          <span className="flex items-center gap-3">
            {c.title} <LanguageBadge code={c.language} className="text-xs" />
          </span>
        }
        subtitle={[c.code, c.term, LANGUAGES[c.language]].filter(Boolean).join(" · ")}
        actions={
          <>
            <Button variant="outline" size="icon" onClick={() => setEdit(true)} aria-label={t("courses.edit")}>
              <Pencil />
            </Button>
            <Button variant="outline" size="icon" onClick={() => setConfirm(true)} aria-label={t("courses.deleteCourse")}>
              <Trash2 />
            </Button>
            {readyCount === 0 ? (
              <Button size="lg" disabled>
                <Sparkles /> {t("course.generate")}
              </Button>
            ) : (
              <Link href={`/courses/${courseId}/generate`} className={buttonVariants({ size: "lg" })}>
                <Sparkles /> {t("course.generate")}
              </Link>
            )}
          </>
        }
      />
      {c.description && <p className="-mt-3 mb-6 max-w-3xl text-sm text-muted-foreground">{c.description}</p>}
      <Tabs value={tab} onValueChange={(v) => setTab(String(v))}>
        <TabsList>
          <TabsTrigger value="lectures">
            {t("course.lectures")} {lectures.data ? `(${lectures.data.length})` : ""}
          </TabsTrigger>
          <TabsTrigger value="generated">
            {t("course.generated")} {gens.data ? `(${gens.data.length})` : ""}
          </TabsTrigger>
          <TabsTrigger value="coverage">{t("course.coverage")}</TabsTrigger>
        </TabsList>
        <TabsContent value="lectures" className="mt-4 space-y-4">
          <LectureUpload courseId={courseId} />
          {lectures.isLoading && <Skeleton className="h-24" />}
          {lectures.data && lectures.data.length === 0 && (
            <EmptyState icon={FileStack} title={t("course.noLectures")} />
          )}
          {lectures.data && lectures.data.length > 0 && <LectureList lectures={lectures.data} courseId={courseId} />}
        </TabsContent>
        <TabsContent value="generated" className="mt-4">
          {gens.isLoading ? <Skeleton className="h-24" /> : <GenerationList generations={gens.data ?? []} />}
        </TabsContent>
        <TabsContent value="coverage" className="mt-4">
          <CoverageMap data={coverage.data} loading={coverage.isLoading} subtitle={t("coverage.courseSubtitle")} />
        </TabsContent>
      </Tabs>
      <CourseFormDialog open={edit} onOpenChange={setEdit} course={c} />
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        onConfirm={remove}
        title={t("courses.deleteCourse")}
        description={t("courses.deleteWarning")}
      />
    </>
  );
}
