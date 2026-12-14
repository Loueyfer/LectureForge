"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Download,
  FileCheck2,
  FileText,
  Library,
  Loader2,
  Pencil,
  Plus,
  Sparkles,
  Trash2,
  XCircle,
} from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { PageHeader } from "@/components/app-shell";
import { BankPickerDialog } from "@/components/bank-picker";
import { CONTENT_TYPE_META, LanguageBadge, StatusBadge } from "@/components/bits";
import { ConfirmDialog } from "@/components/confirm";
import { CoverageMap } from "@/components/coverage-map";
import { ItemCard } from "@/components/generation/item-card";
import { JobSteps } from "@/components/job-progress";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { useI18n } from "@/i18n/provider";
import { api, exportUrl } from "@/lib/api";
import { qk, useCourse, useCoverage, useGeneration } from "@/lib/queries";
import type { GenerationDetail, Item } from "@/lib/types";
import { cn } from "@/lib/utils";

export default function GenerationPage() {
  const { generationId } = useParams<{ generationId: string }>();
  const { t, tx } = useI18n();
  const router = useRouter();
  const qc = useQueryClient();
  const gen = useGeneration(generationId);
  const course = useCourse(gen.data?.course_id ?? "");
  const [tab, setTab] = useState("items");
  const coverage = useCoverage(generationId, tab === "coverage");
  const [version, setVersion] = useState("A");
  const [bankOpen, setBankOpen] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [renaming, setRenaming] = useState(false);

  const g = gen.data;
  const versions = useMemo(() => [...new Set(g?.items.map((i) => i.version) ?? [])].sort(), [g?.items]);
  const items = useMemo(
    () => (g?.items ?? []).filter((i) => i.version === version).sort((a, b) => a.position - b.position),
    [g?.items, version],
  );

  // refresh coverage when items change
  useEffect(() => {
    if (tab === "coverage") qc.invalidateQueries({ queryKey: qk.coverage(generationId) });
  }, [g?.updated_at, tab, generationId, qc]);

  if (gen.isLoading) return <Skeleton className="h-64" />;
  if (!g) return null;

  const Icon = CONTENT_TYPE_META[g.content_type]?.icon ?? Sparkles;
  const isQuestions = CONTENT_TYPE_META[g.content_type]?.group !== "simple";
  const totalPoints = items.reduce((s, i) => s + (i.points || 0), 0);

  async function move(index: number, dir: -1 | 1) {
    const ids = items.map((i) => i.id);
    const j = index + dir;
    [ids[index], ids[j]] = [ids[j], ids[index]];
    qc.setQueryData<GenerationDetail>(qk.generation(generationId), (old) =>
      old
        ? {
            ...old,
            items: old.items.map((it) => (ids.includes(it.id) ? { ...it, position: ids.indexOf(it.id) + 1 } : it)),
          }
        : old,
    );
    await api(`/generations/${generationId}/reorder`, { method: "POST", json: { item_ids: ids } }).catch((e) =>
      toast.error(e.message),
    );
  }
  async function addFromBank(ids: string[]) {
    for (const id of ids)
      await api(`/generations/${generationId}/items`, { method: "POST", json: { bank_question_id: id, version } });
    qc.invalidateQueries({ queryKey: qk.generation(generationId) });
  }
  async function addBlank() {
    await api<Item>(`/generations/${generationId}/items`, {
      method: "POST",
      json: { item_type: "short_answer", question: "", points: 1, version },
    });
    qc.invalidateQueries({ queryKey: qk.generation(generationId) });
  }
  async function rename(title: string) {
    setRenaming(false);
    if (!title.trim() || title === g?.title) return;
    await api(`/generations/${generationId}`, { method: "PATCH", json: { title } });
    qc.invalidateQueries({ queryKey: qk.generation(generationId) });
  }
  async function remove() {
    await api(`/generations/${generationId}`, { method: "DELETE" });
    qc.invalidateQueries({ queryKey: ["generations"] });
    router.replace(`/courses/${g?.course_id}`);
  }
  async function cancel() {
    if (g?.job_id) await api(`/jobs/${g.job_id}/cancel`, { method: "POST" }).catch(() => undefined);
    qc.invalidateQueries({ queryKey: qk.generation(generationId) });
  }

  return (
    <>
      <PageHeader
        eyebrow={
          <Link href={`/courses/${g.course_id}`} className="hover:text-foreground">
            {course.data?.title ?? "…"}
          </Link>
        }
        title={
          renaming ? (
            <Input autoFocus defaultValue={g.title} className="h-9 text-xl font-semibold" onBlur={(e) => rename(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && rename((e.target as HTMLInputElement).value)} />
          ) : (
            <span className="flex items-center gap-3">
              <span className="flex size-9 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <Icon className="size-5" />
              </span>
              {g.title}
              <Button variant="ghost" size="icon-sm" onClick={() => setRenaming(true)} aria-label={t("review.rename")}>
                <Pencil />
              </Button>
            </span>
          )
        }
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            {tx(`types.${g.content_type}.label`)} · {g.item_count} {t("common.items")}
            {isQuestions && totalPoints > 0 && ` · ${t("review.totalPoints", { points: totalPoints })}`}
            <LanguageBadge code={g.language} />
            <StatusBadge status={g.status} />
          </span>
        }
        actions={
          <Button variant="outline" size="icon" onClick={() => setConfirm(true)} aria-label={t("common.delete")}>
            <Trash2 />
          </Button>
        }
      />

      {(g.status === "queued" || g.status === "running") && (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Loader2 className="size-5 animate-spin text-primary" /> {t("progress.title")}
            </CardTitle>
            <CardDescription>{g.prompt || tx(`types.${g.content_type}.desc`)}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {g.job ? <JobSteps job={g.job} /> : <p className="text-sm text-muted-foreground">{t("progress.queued")}</p>}
            <Button variant="outline" size="sm" onClick={cancel}>
              <XCircle /> {t("progress.cancel")}
            </Button>
          </CardContent>
        </Card>
      )}

      {g.status === "failed" && (
        <Alert variant="destructive">
          <AlertTriangle />
          <AlertTitle>{t("progress.failed")}</AlertTitle>
          <AlertDescription>
            <p>{g.error}</p>
            <Link href={`/courses/${g.course_id}/generate`} className={cn(buttonVariants({ variant: "outline", size: "sm" }), "mt-3")}>
              {t("progress.retry")}
            </Link>
          </AlertDescription>
        </Alert>
      )}

      {g.status === "ready" && (
        <Tabs value={tab} onValueChange={(v) => setTab(String(v))}>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <TabsList>
              <TabsTrigger value="items">{t("review.items")}</TabsTrigger>
              <TabsTrigger value="coverage">{t("review.coverage")}</TabsTrigger>
              <TabsTrigger value="export">{t("review.export")}</TabsTrigger>
              <TabsTrigger value="report">{t("review.report")}</TabsTrigger>
            </TabsList>
            {tab === "items" && versions.length > 1 && (
              <ToggleGroup value={[version]} onValueChange={(v) => v[0] && setVersion(v[0])} variant="outline">
                {versions.map((v) => (
                  <ToggleGroupItem key={v} value={v} className="px-3">
                    {t("review.version")} {v}
                  </ToggleGroupItem>
                ))}
              </ToggleGroup>
            )}
          </div>

          <TabsContent value="items" className="mt-4 space-y-3">
            {(g.report.warnings?.length ?? 0) > 0 && (
              <Alert>
                <AlertTriangle />
                <AlertTitle>{t("review.warnings")}</AlertTitle>
                <AlertDescription>
                  <ul className="list-disc pl-4">
                    {g.report.warnings!.slice(0, 6).map((w, i) => (
                      <li key={i}>{w}</li>
                    ))}
                  </ul>
                </AlertDescription>
              </Alert>
            )}
            {items.length === 0 && <p className="text-sm text-muted-foreground">{t("review.noItems")}</p>}
            {items.map((item, i) => (
              <ItemCard
                key={item.id}
                item={item}
                number={i + 1}
                generationId={generationId}
                onMove={(dir) => move(i, dir)}
                isFirst={i === 0}
                isLast={i === items.length - 1}
              />
            ))}
            {isQuestions && (
              <div className="flex gap-2 pt-2">
                <Button variant="outline" onClick={addBlank}>
                  <Plus /> {t("review.addQuestion")}
                </Button>
                <Button variant="outline" onClick={() => setBankOpen(true)}>
                  <Library /> {t("review.addFromBank")}
                </Button>
              </div>
            )}
          </TabsContent>

          <TabsContent value="coverage" className="mt-4">
            <CoverageMap data={coverage.data} loading={coverage.isLoading} />
          </TabsContent>

          <TabsContent value="export" className="mt-4">
            <ExportPanel generation={g} versions={versions} isQuestions={isQuestions} />
          </TabsContent>

          <TabsContent value="report" className="mt-4">
            <QualityReport generation={g} />
          </TabsContent>
        </Tabs>
      )}
      <BankPickerDialog open={bankOpen} onOpenChange={setBankOpen} onConfirm={addFromBank} />
      <ConfirmDialog open={confirm} onOpenChange={setConfirm} onConfirm={remove} />
    </>
  );
}

function ExportPanel({ generation, versions, isQuestions }: { generation: GenerationDetail; versions: string[]; isQuestions: boolean }) {
  const { t } = useI18n();
  const [version, setVersion] = useState(versions[0] ?? "A");
  const options = versions.length > 1 ? [...versions, "all"] : versions;
  const cards = isQuestions
    ? [
        { variant: "student" as const, icon: FileText, title: t("export.student"), desc: t("export.studentDesc") },
        { variant: "key" as const, icon: FileCheck2, title: t("export.key"), desc: t("export.keyDesc") },
      ]
    : [
        { variant: "student" as const, icon: FileText, title: t("export.document"), desc: t("export.documentDesc") },
        { variant: "key" as const, icon: FileCheck2, title: `${t("export.document")} + ${t("review.sources")}`, desc: t("export.keyDesc") },
      ];
  return (
    <div className="space-y-4">
      <div>
        <h2 className="font-medium">{t("export.title")}</h2>
        <p className="text-sm text-muted-foreground">{t("export.subtitle")}</p>
      </div>
      {options.length > 1 && (
        <ToggleGroup value={[version]} onValueChange={(v) => v[0] && setVersion(v[0])} variant="outline">
          {options.map((v) => (
            <ToggleGroupItem key={v} value={v} className="px-3">
              {v === "all" ? t("export.allVersions") : `${t("review.version")} ${v}`}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
      )}
      <div className="grid gap-4 md:grid-cols-2">
        {cards.map(({ variant, icon: Icon, title, desc }) => (
          <Card key={variant}>
            <CardContent className="flex items-start gap-4">
              <div className="flex size-11 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <Icon className="size-5" />
              </div>
              <div className="flex-1">
                <div className="font-medium">{title}</div>
                <p className="mb-3 text-sm text-muted-foreground">{desc}</p>
                <a href={exportUrl(generation.id, variant, version)} className={buttonVariants()} download>
                  <Download /> {t("export.download")}
                </a>
              </div>
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}

function QualityReport({ generation }: { generation: GenerationDetail }) {
  const { t, tx } = useI18n();
  const r = generation.report;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      {r.calibration && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t("review.calibration")}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {(["easy", "medium", "hard"] as const).map((d) => {
              const target = r.calibration!.target[d] ?? 0;
              const actual = r.calibration!.actual[d] ?? 0;
              const max = Math.max(1, ...Object.values(r.calibration!.target), ...Object.values(r.calibration!.actual));
              return (
                <div key={d} className="grid grid-cols-[5rem_1fr] items-center gap-3 text-sm">
                  <span className="capitalize">{tx(`difficulty.${d}`)}</span>
                  <div className="space-y-1">
                    <div className="h-2 rounded-full bg-muted">
                      <div className="h-2 rounded-full bg-primary/40" style={{ width: `${(target / max) * 100}%` }} />
                    </div>
                    <div className="h-2 rounded-full bg-muted">
                      <div className="h-2 rounded-full bg-primary" style={{ width: `${(actual / max) * 100}%` }} />
                    </div>
                  </div>
                </div>
              );
            })}
            <div className="flex gap-4 text-xs text-muted-foreground">
              <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-primary/40" /> {t("review.target")}</span>
              <span className="flex items-center gap-1.5"><span className="size-2 rounded-full bg-primary" /> {t("review.actual")}</span>
            </div>
            <div className="flex flex-wrap gap-1.5 pt-1">
              {Object.entries(r.calibration.bloom).map(([b, n]) => (
                <span key={b} className="rounded-md bg-muted px-2 py-0.5 text-xs">
                  {tx(`bloom.${b}`, b)}: <b>{n}</b>
                </span>
              ))}
            </div>
          </CardContent>
        </Card>
      )}
      {r.validation_rounds && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">{t("review.validationRounds")}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2 text-sm">
            {r.validation_rounds.map((v) => (
              <div key={v.attempt} className="flex items-center justify-between rounded-md bg-muted/50 px-3 py-2">
                <span>#{v.attempt}</span>
                <span>{t("review.passed", { passed: v.passed, checked: v.checked })}</span>
              </div>
            ))}
            {r.counts && (
              <p className="pt-2 text-xs text-muted-foreground">
                {r.counts.flagged} {t("review.flagged").toLowerCase()} · {r.counts.duplicates} duplicates · {r.counts.sources} {t("review.sources").toLowerCase()}
              </p>
            )}
          </CardContent>
        </Card>
      )}
      {r.models && (
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle className="text-base">{t("review.models")}</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-x-6 gap-y-1 text-xs sm:grid-cols-2">
            {Object.entries(r.models).map(([agent, chain]) => (
              <div key={agent} className="flex justify-between gap-3 border-b py-1.5 last:border-0">
                <span className="font-medium">{agent}</span>
                <span className="truncate font-mono text-muted-foreground">{chain}</span>
              </div>
            ))}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
