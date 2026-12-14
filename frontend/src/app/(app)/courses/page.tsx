"use client";

import { BookOpen, FileStack, Layers, Plus } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { PageHeader } from "@/components/app-shell";
import { EmptyState, LanguageBadge, timeAgo } from "@/components/bits";
import { CourseFormDialog } from "@/components/course/course-form-dialog";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/i18n/provider";
import { useCourses } from "@/lib/queries";

export default function CoursesPage() {
  const { t, locale } = useI18n();
  const courses = useCourses();
  const [open, setOpen] = useState(false);

  return (
    <>
      <PageHeader
        title={t("courses.title")}
        subtitle={t("courses.subtitle")}
        actions={
          <Button onClick={() => setOpen(true)}>
            <Plus /> {t("courses.new")}
          </Button>
        }
      />
      {courses.isLoading && (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-40" />
          ))}
        </div>
      )}
      {courses.data?.length === 0 && (
        <EmptyState
          icon={BookOpen}
          title={t("courses.empty")}
          subtitle={t("courses.emptySub")}
          action={
            <Button onClick={() => setOpen(true)}>
              <Plus /> {t("courses.new")}
            </Button>
          }
        />
      )}
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {courses.data?.map((c) => (
          <Link key={c.id} href={`/courses/${c.id}`} className="group">
            <Card className="h-full transition-all group-hover:-translate-y-0.5 group-hover:border-primary/40 group-hover:shadow-md">
              <CardHeader>
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs text-muted-foreground">
                    {[c.code, c.term].filter(Boolean).join(" · ") || "—"}
                  </span>
                  <LanguageBadge code={c.language} />
                </div>
                <CardTitle className="text-lg leading-snug">{c.title}</CardTitle>
                {c.description && <CardDescription className="line-clamp-2">{c.description}</CardDescription>}
              </CardHeader>
              <CardContent className="flex items-center gap-4 text-xs text-muted-foreground">
                <span className="flex items-center gap-1.5">
                  <FileStack className="size-3.5" /> {t("courses.lectures", { n: c.lecture_count })}
                </span>
                <span className="flex items-center gap-1.5">
                  <Layers className="size-3.5" /> {t("courses.generations", { n: c.generation_count })}
                </span>
                <span className="ml-auto">{timeAgo(c.updated_at, locale)}</span>
              </CardContent>
            </Card>
          </Link>
        ))}
      </div>
      <CourseFormDialog open={open} onOpenChange={setOpen} />
    </>
  );
}
