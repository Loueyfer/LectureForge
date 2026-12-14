"use client";

import { ArrowRight, BookOpen, FileStack, Layers, Loader2, Plus, Sparkles, Upload } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { PageHeader } from "@/components/app-shell";
import { CONTENT_TYPE_META, StatusBadge, timeAgo } from "@/components/bits";
import { CourseFormDialog } from "@/components/course/course-form-dialog";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useI18n } from "@/i18n/provider";
import { useCourses, useGenerations, useMe, useStats } from "@/lib/queries";
import { cn } from "@/lib/utils";

export default function DashboardPage() {
  const { t, tx, locale } = useI18n();
  const me = useMe();
  const stats = useStats();
  const gens = useGenerations();
  const courses = useCourses();
  const [open, setOpen] = useState(false);
  const courseTitle = (id: string) => courses.data?.find((c) => c.id === id)?.title ?? "";

  const cards = [
    { label: t("dashboard.courses"), value: stats.data?.courses, icon: BookOpen },
    { label: t("dashboard.lectures"), value: stats.data?.lectures, icon: FileStack },
    { label: t("dashboard.generations"), value: stats.data?.generations, icon: Layers },
    { label: t("dashboard.activeJobs"), value: stats.data?.active_jobs, icon: Loader2 },
  ];

  return (
    <>
      <PageHeader
        title={t("dashboard.greeting", { name: me.data?.full_name?.split(" ").slice(-1)[0] || me.data?.email || "" })}
        subtitle={t("dashboard.subtitle")}
        actions={
          <Button onClick={() => setOpen(true)}>
            <Plus /> {t("dashboard.newCourse")}
          </Button>
        }
      />
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        {cards.map(({ label, value, icon: Icon }) => (
          <Card key={label}>
            <CardContent className="flex items-center gap-4">
              <div className="flex size-10 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <Icon className="size-5" />
              </div>
              <div>
                <div className="text-2xl font-semibold tabular-nums">
                  {value ?? <Skeleton className="h-7 w-8" />}
                </div>
                <div className="text-xs text-muted-foreground">{label}</div>
              </div>
            </CardContent>
          </Card>
        ))}
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-[2fr_1fr]">
        <Card>
          <CardHeader>
            <CardTitle>{t("dashboard.recent")}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-1">
            {gens.isLoading && [0, 1, 2].map((i) => <Skeleton key={i} className="h-12" />)}
            {gens.data?.length === 0 && <p className="py-6 text-sm text-muted-foreground">{t("dashboard.noRecent")}</p>}
            {gens.data?.slice(0, 8).map((g) => {
              const Icon = CONTENT_TYPE_META[g.content_type]?.icon ?? Sparkles;
              return (
                <Link
                  key={g.id}
                  href={`/generations/${g.id}`}
                  className="flex items-center gap-3 rounded-lg px-2 py-2.5 transition-colors hover:bg-muted"
                >
                  <div className="flex size-9 items-center justify-center rounded-md bg-muted text-muted-foreground">
                    <Icon className="size-4" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-medium">{g.title}</div>
                    <div className="truncate text-xs text-muted-foreground">
                      {tx(`types.${g.content_type}.label`)} · {courseTitle(g.course_id)} · {timeAgo(g.created_at, locale)}
                    </div>
                  </div>
                  <StatusBadge status={g.status} />
                </Link>
              );
            })}
          </CardContent>
        </Card>
        <Card className="bg-gradient-to-br from-primary/10 via-card to-card">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Sparkles className="size-4 text-primary" /> {t("dashboard.quickStart")}
            </CardTitle>
          </CardHeader>
          <CardContent>
            <ol className="space-y-4">
              {[
                { icon: BookOpen, text: t("dashboard.step1") },
                { icon: Upload, text: t("dashboard.step2") },
                { icon: Sparkles, text: t("dashboard.step3") },
              ].map(({ icon: Icon, text }, i) => (
                <li key={text} className="flex items-center gap-3 text-sm">
                  <span className="flex size-7 items-center justify-center rounded-full bg-primary text-xs font-semibold text-primary-foreground">
                    {i + 1}
                  </span>
                  <Icon className="size-4 text-muted-foreground" />
                  {text}
                </li>
              ))}
            </ol>
            <Link href="/courses" className={cn(buttonVariants({ variant: "outline" }), "mt-6 w-full")}>
              {t("nav.courses")} <ArrowRight />
            </Link>
          </CardContent>
        </Card>
      </div>
      <CourseFormDialog open={open} onOpenChange={setOpen} />
    </>
  );
}
