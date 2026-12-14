"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Library, Search, Tag, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import { PageHeader } from "@/components/app-shell";
import { DifficultyBadge, EmptyState, LanguageBadge } from "@/components/bits";
import { ConfirmDialog } from "@/components/confirm";
import { Citations } from "@/components/generation/citations";
import { Markdown } from "@/components/markdown";
import { SimpleSelect } from "@/components/simple-select";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { useI18n } from "@/i18n/provider";
import { api } from "@/lib/api";
import { useBank, useBankTags, useCourses } from "@/lib/queries";
import type { BankQuestion } from "@/lib/types";

const TYPES = ["multiple_choice", "multiple_select", "true_false", "short_answer", "long_answer", "numerical", "problem", "proof", "coding", "fill_in_blank"];

export default function BankPage() {
  const { t, tx } = useI18n();
  const [q, setQ] = useState("");
  const [semantic, setSemantic] = useState(false);
  const [type, setType] = useState("all");
  const [difficulty, setDifficulty] = useState("all");
  const [course, setCourse] = useState("all");
  const [tag, setTag] = useState<string | null>(null);
  const courses = useCourses();
  const tags = useBankTags();
  const params = useMemo(() => {
    const p = new URLSearchParams();
    if (q.trim()) p.set("q", q.trim());
    if (semantic && q.trim()) p.set("semantic", "true");
    if (type !== "all") p.set("item_type", type);
    if (difficulty !== "all") p.set("difficulty", difficulty);
    if (course !== "all") p.set("course_id", course);
    if (tag) p.set("tag", tag);
    return p;
  }, [q, semantic, type, difficulty, course, tag]);
  const bank = useBank(params);

  return (
    <>
      <PageHeader title={t("bank.title")} subtitle={t("bank.subtitle")} />
      <Card className="mb-4">
        <CardContent className="flex flex-col gap-3 lg:flex-row lg:items-center">
          <div className="relative flex-1">
            <Search className="absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
            <Input className="pl-8" placeholder={t("bank.search")} value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          <label className="flex items-center gap-2 text-sm">
            <Switch checked={semantic} onCheckedChange={setSemantic} /> {t("bank.semantic")}
          </label>
          <SimpleSelect className="lg:w-44" value={type} onChange={setType}
            options={[{ value: "all", label: t("bank.allTypes") }, ...TYPES.map((x) => ({ value: x, label: tx(`itemTypes.${x}`) }))]} />
          <SimpleSelect className="lg:w-40" value={difficulty} onChange={setDifficulty}
            options={[{ value: "all", label: t("bank.allDifficulties") }, ...["easy", "medium", "hard"].map((d) => ({ value: d, label: tx(`difficulty.${d}`) }))]} />
          <SimpleSelect className="lg:w-48" value={course} onChange={setCourse}
            options={[{ value: "all", label: t("nav.courses") }, ...(courses.data ?? []).map((c) => ({ value: c.id, label: c.title }))]} />
        </CardContent>
      </Card>
      {(tags.data?.length ?? 0) > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-1.5">
          <Tag className="size-4 text-muted-foreground" />
          {tags.data!.map((tg) => (
            <button key={tg} type="button" onClick={() => setTag(tag === tg ? null : tg)}>
              <Badge variant={tag === tg ? "default" : "outline"}>#{tg}</Badge>
            </button>
          ))}
        </div>
      )}
      {bank.isLoading && <Skeleton className="h-40" />}
      {bank.data?.length === 0 && <EmptyState icon={Library} title={t("bank.empty")} />}
      <div className="space-y-3">
        {bank.data?.map((b) => <BankCard key={b.id} q={b} />)}
      </div>
    </>
  );
}

function BankCard({ q }: { q: BankQuestion }) {
  const { t, tx } = useI18n();
  const qc = useQueryClient();
  const [confirm, setConfirm] = useState(false);
  const [tagsText, setTagsText] = useState(q.tags.join(", "));

  async function saveTags() {
    const tags = tagsText.split(",").map((s) => s.trim()).filter(Boolean);
    if (tags.join(",") === q.tags.join(",")) return;
    await api(`/bank/${q.id}`, { method: "PATCH", json: { tags } }).catch((e) => toast.error(e.message));
    qc.invalidateQueries({ queryKey: ["bank"] });
    qc.invalidateQueries({ queryKey: ["bank-tags"] });
  }
  async function remove() {
    await api(`/bank/${q.id}`, { method: "DELETE" });
    qc.invalidateQueries({ queryKey: ["bank"] });
  }

  return (
    <Card>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <span className="font-medium">{tx(`itemTypes.${q.item_type}`, q.item_type)}</span>
          <Badge variant="secondary">{q.points} {t("common.points")}</Badge>
          <DifficultyBadge value={q.difficulty} />
          <Badge variant="outline">{tx(`bloom.${q.bloom_level}`, q.bloom_level)}</Badge>
          <LanguageBadge code={q.language} />
          <span className="text-xs text-muted-foreground">{t("bank.used", { n: q.times_used })}</span>
          <Button variant="ghost" size="icon-sm" className="ml-auto" onClick={() => setConfirm(true)} aria-label={t("common.delete")}>
            <Trash2 />
          </Button>
        </div>
        <Markdown>{q.question}</Markdown>
        {q.options.length > 0 && (
          <ul className="grid gap-1 text-sm sm:grid-cols-2">
            {q.options.map((o) => (
              <li key={o.label} className={o.correct ? "font-medium text-success" : ""}>
                {o.label}) {o.text}
              </li>
            ))}
          </ul>
        )}
        <div className="flex flex-wrap items-center justify-between gap-3 border-t pt-3">
          <Citations citations={q.citations} />
          <Input
            className="h-8 max-w-xs text-xs"
            value={tagsText}
            placeholder={t("bank.tagsPlaceholder")}
            onChange={(e) => setTagsText(e.target.value)}
            onBlur={saveTags}
          />
        </div>
      </CardContent>
      <ConfirmDialog open={confirm} onOpenChange={setConfirm} onConfirm={remove} />
    </Card>
  );
}
