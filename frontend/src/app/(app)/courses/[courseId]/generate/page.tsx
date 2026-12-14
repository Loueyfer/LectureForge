"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, Check, FileText, Library, Loader2, Sparkles } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import { PageHeader } from "@/components/app-shell";
import { BankPickerDialog } from "@/components/bank-picker";
import { CONTENT_TYPE_META, LanguageBadge, LANGUAGES } from "@/components/bits";
import { SimpleSelect } from "@/components/simple-select";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Slider } from "@/components/ui/slider";
import { Textarea } from "@/components/ui/textarea";
import { useI18n, type MessageKey } from "@/i18n/provider";
import { api } from "@/lib/api";
import { qk, useCourse, useGenerations, useLectures } from "@/lib/queries";
import type { ContentType, Generation, ItemType } from "@/lib/types";
import { cn } from "@/lib/utils";

const ITEM_TYPES: ItemType[] = [
  "multiple_choice", "multiple_select", "true_false", "short_answer", "long_answer",
  "numerical", "problem", "proof", "coding", "fill_in_blank",
];
const DEFAULT_N: Partial<Record<ContentType, number>> = {
  exam: 10, quiz: 8, homework: 5, practice_set: 8, exam_versions: 8, flashcards: 20, glossary: 25, study_guide: 6,
};
const GROUPS = ["assessment", "solutions", "simple"] as const;

export default function GeneratePage() {
  const { courseId } = useParams<{ courseId: string }>();
  const { t, tx } = useI18n();
  const router = useRouter();
  const qc = useQueryClient();
  const course = useCourse(courseId);
  const lectures = useLectures(courseId);
  const gens = useGenerations(courseId);

  const [step, setStep] = useState(0);
  const [picked, setPicked] = useState<string[] | null>(null); // null = all ready lectures
  const [type, setType] = useState<ContentType>("exam");
  const [numItems, setNumItems] = useState(10);
  const [itemTypes, setItemTypes] = useState<ItemType[]>([]);
  const [mix, setMix] = useState({ easy: 30, medium: 50, hard: 20 });
  const [totalPoints, setTotalPoints] = useState<string>("");
  const [duration, setDuration] = useState<string>("");
  const [versions, setVersions] = useState(2);
  const [languageChoice, setLanguage] = useState<string>("");
  const [prompt, setPrompt] = useState("");
  const [title, setTitle] = useState("");
  const [sourceGen, setSourceGen] = useState<string>("none");
  const [bankIds, setBankIds] = useState<string[]>([]);
  const [bankOpen, setBankOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  const ready = useMemo(() => lectures.data?.filter((l) => l.status === "ready") ?? [], [lectures.data]);
  const selected = picked ?? ready.map((l) => l.id);
  const setSelected = (fn: (s: string[]) => string[]) => setPicked(fn(selected));
  const language = languageChoice || course.data?.language || "en";

  const group = CONTENT_TYPE_META[type].group;
  const assessmentSources = (gens.data ?? []).filter(
    (g: Generation) => g.status === "ready" && CONTENT_TYPE_META[g.content_type]?.group === "assessment",
  );
  const steps: MessageKey[] = ["wizard.stepLectures", "wizard.stepType", "wizard.stepOptions", "wizard.stepReview"];
  const canNext =
    (step === 0 && selected.length > 0) ||
    step === 1 ||
    (step === 2 && (group !== "solutions" || sourceGen !== "none" || prompt.trim().length > 0));

  function pickType(ct: ContentType) {
    setType(ct);
    if (DEFAULT_N[ct]) setNumItems(DEFAULT_N[ct]!);
  }

  async function start() {
    setBusy(true);
    try {
      const body = {
        course_id: courseId,
        lecture_ids: selected,
        content_type: type,
        title: title.trim() || null,
        language,
        prompt,
        options: {
          num_items: numItems,
          item_types: itemTypes,
          difficulty: mix,
          total_points: totalPoints ? Number(totalPoints) : null,
          duration_minutes: duration ? Number(duration) : null,
          num_versions: versions,
          include_bank_question_ids: group === "assessment" ? bankIds : [],
          source_generation_id: group === "solutions" && sourceGen !== "none" ? sourceGen : null,
        },
      };
      const gen = await api<Generation>("/generations", { method: "POST", json: body });
      qc.invalidateQueries({ queryKey: qk.generations(courseId) });
      router.push(`/generations/${gen.id}`);
    } catch (err) {
      toast.error((err as Error).message);
      setBusy(false);
    }
  }

  const numLabel: MessageKey =
    type === "flashcards" ? "wizard.numCards" : type === "glossary" ? "wizard.numTerms" : type === "study_guide" ? "wizard.numSections" : "wizard.numItems";

  return (
    <>
      <PageHeader
        eyebrow={<Link href={`/courses/${courseId}`} className="hover:text-foreground">{course.data?.title}</Link>}
        title={t("wizard.title")}
      />
      {/* stepper */}
      <ol className="mb-6 flex flex-wrap items-center gap-2">
        {steps.map((s, i) => (
          <li key={s} className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => i < step && setStep(i)}
              className={cn(
                "flex items-center gap-2 rounded-full border px-3 py-1.5 text-sm transition-colors",
                i === step && "border-primary bg-primary text-primary-foreground",
                i < step && "border-primary/40 text-primary hover:bg-primary/5",
                i > step && "text-muted-foreground",
              )}
            >
              <span className="flex size-5 items-center justify-center rounded-full bg-background/20 text-xs font-semibold">
                {i < step ? <Check className="size-3.5" /> : i + 1}
              </span>
              {t(s)}
            </button>
            {i < steps.length - 1 && <span className="h-px w-6 bg-border" />}
          </li>
        ))}
      </ol>

      <Card>
        <CardContent className="min-h-[22rem]">
          {step === 0 && (
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <h2 className="font-medium">{t("wizard.selectLectures")}</h2>
                <Button variant="ghost" size="sm" onClick={() => setPicked(ready.map((l) => l.id))}>
                  {t("wizard.selectAll")}
                </Button>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                {lectures.data?.map((l) => {
                  const disabled = l.status !== "ready";
                  const checked = selected.includes(l.id);
                  return (
                    <label
                      key={l.id}
                      className={cn(
                        "flex cursor-pointer items-center gap-3 rounded-lg border p-3 transition-colors",
                        checked && "border-primary/50 bg-primary/5",
                        disabled && "cursor-not-allowed opacity-50",
                      )}
                    >
                      <Checkbox
                        checked={checked}
                        disabled={disabled}
                        onCheckedChange={(c) =>
                          setSelected((s) => (c ? [...s, l.id] : s.filter((x) => x !== l.id)))
                        }
                      />
                      <FileText className="size-4 text-muted-foreground" />
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-sm font-medium">{l.title}</div>
                        <div className="text-xs text-muted-foreground">
                          {disabled ? t("wizard.notReady") : `${l.page_count} ${t("common.pages")}`}
                        </div>
                      </div>
                      <LanguageBadge code={l.language} />
                    </label>
                  );
                })}
              </div>
            </div>
          )}

          {step === 1 && (
            <div className="space-y-6">
              <h2 className="font-medium">{t("wizard.chooseType")}</h2>
              {GROUPS.map((g) => (
                <div key={g}>
                  <div className="mb-2 text-xs font-medium uppercase tracking-wide text-muted-foreground">
                    {t(`wizard.groups.${g}`)}
                  </div>
                  <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                    {(Object.keys(CONTENT_TYPE_META) as ContentType[])
                      .filter((ct) => CONTENT_TYPE_META[ct].group === g)
                      .map((ct) => {
                        const Icon = CONTENT_TYPE_META[ct].icon;
                        return (
                          <button
                            type="button"
                            key={ct}
                            onClick={() => pickType(ct)}
                            className={cn(
                              "flex items-start gap-3 rounded-lg border p-3 text-left transition-all hover:border-primary/50",
                              type === ct && "border-primary bg-primary/5 ring-2 ring-primary/20",
                            )}
                          >
                            <div className="flex size-9 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary">
                              <Icon className="size-4" />
                            </div>
                            <div>
                              <div className="text-sm font-medium">{tx(`types.${ct}.label`)}</div>
                              <div className="text-xs text-muted-foreground">{tx(`types.${ct}.desc`)}</div>
                            </div>
                          </button>
                        );
                      })}
                  </div>
                </div>
              ))}
            </div>
          )}

          {step === 2 && (
            <div className="grid gap-6 lg:grid-cols-2">
              <div className="space-y-5">
                {group === "solutions" && (
                  <div className="space-y-1.5">
                    <Label>{t("wizard.sourceGeneration")}</Label>
                    <SimpleSelect
                      value={sourceGen}
                      onChange={setSourceGen}
                      options={[
                        { value: "none", label: t("wizard.sourceNone") },
                        ...assessmentSources.map((g) => ({ value: g.id, label: g.title })),
                      ]}
                    />
                  </div>
                )}
                {type !== "lecture_summary" && group !== "solutions" && (
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <Label>{t(numLabel)}</Label>
                      <span className="text-sm font-semibold tabular-nums">{numItems}</span>
                    </div>
                    <Slider
                      min={1}
                      max={type === "glossary" || type === "flashcards" ? 60 : 40}
                      value={numItems}
                      onValueChange={(v) => setNumItems(Array.isArray(v) ? v[0] : v)}
                    />
                  </div>
                )}
                {group === "assessment" && (
                  <>
                    <div className="space-y-2">
                      <Label>{t("wizard.itemTypes")}</Label>
                      <div className="flex flex-wrap gap-1.5">
                        {ITEM_TYPES.map((it) => {
                          const on = itemTypes.includes(it);
                          return (
                            <button
                              key={it}
                              type="button"
                              onClick={() => setItemTypes((s) => (on ? s.filter((x) => x !== it) : [...s, it]))}
                              className={cn(
                                "rounded-full border px-2.5 py-1 text-xs transition-colors",
                                on ? "border-primary bg-primary text-primary-foreground" : "hover:border-primary/50",
                              )}
                            >
                              {tx(`itemTypes.${it}`)}
                            </button>
                          );
                        })}
                      </div>
                      <p className="text-xs text-muted-foreground">{t("wizard.itemTypesHint")}</p>
                    </div>
                    <div className="space-y-2">
                      <Label>{t("wizard.difficulty")}</Label>
                      <DifficultyMixer value={mix} onChange={setMix} />
                    </div>
                    <div className="grid grid-cols-2 gap-3">
                      <div className="space-y-1.5">
                        <Label htmlFor="pts">
                          {t("wizard.totalPoints")} <span className="text-muted-foreground">({t("wizard.optional")})</span>
                        </Label>
                        <Input id="pts" type="number" min={1} value={totalPoints} onChange={(e) => setTotalPoints(e.target.value)} />
                      </div>
                      <div className="space-y-1.5">
                        <Label htmlFor="dur">
                          {t("wizard.duration")} <span className="text-muted-foreground">({t("wizard.optional")})</span>
                        </Label>
                        <Input id="dur" type="number" min={5} value={duration} onChange={(e) => setDuration(e.target.value)} />
                      </div>
                    </div>
                    {type === "exam_versions" && (
                      <div className="space-y-1.5">
                        <Label>{t("wizard.versions")}</Label>
                        <SimpleSelect
                          value={String(versions)}
                          onChange={(v) => setVersions(Number(v))}
                          options={[2, 3, 4, 5].map((n) => ({ value: String(n), label: `${n} (A–${String.fromCharCode(64 + n)})` }))}
                        />
                      </div>
                    )}
                  </>
                )}
              </div>
              <div className="space-y-5">
                <div className="space-y-1.5">
                  <Label>{t("wizard.language")}</Label>
                  <SimpleSelect
                    value={language}
                    onChange={setLanguage}
                    options={Object.entries(LANGUAGES).map(([value, label]) => ({ value, label }))}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="prompt">{t("wizard.prompt")}</Label>
                  <Textarea
                    id="prompt"
                    rows={group === "solutions" ? 9 : 5}
                    value={prompt}
                    onChange={(e) => setPrompt(e.target.value)}
                    placeholder={group === "solutions" && sourceGen === "none" ? t("wizard.problemsPlaceholder") : t("wizard.promptPlaceholder")}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="title">{t("wizard.titleField")}</Label>
                  <Input id="title" value={title} onChange={(e) => setTitle(e.target.value)} />
                </div>
                {group === "assessment" && (
                  <Button variant="outline" onClick={() => setBankOpen(true)}>
                    <Library /> {t("wizard.bankQuestions")}
                    {bankIds.length > 0 && <span className="text-primary">· {t("wizard.bankPick", { n: bankIds.length })}</span>}
                  </Button>
                )}
              </div>
            </div>
          )}

          {step === 3 && (
            <div className="space-y-4">
              <h2 className="font-medium">{t("wizard.summary")}</h2>
              <dl className="grid gap-x-8 gap-y-3 text-sm sm:grid-cols-[auto_1fr]">
                <dt className="text-muted-foreground">{t("wizard.stepType")}</dt>
                <dd className="font-medium">{tx(`types.${type}.label`)}</dd>
                <dt className="text-muted-foreground">{t("wizard.stepLectures")}</dt>
                <dd>{lectures.data?.filter((l) => selected.includes(l.id)).map((l) => l.title).join(", ")}</dd>
                {type !== "lecture_summary" && group !== "solutions" && (
                  <>
                    <dt className="text-muted-foreground">{t(numLabel)}</dt>
                    <dd>{numItems}</dd>
                  </>
                )}
                {group === "assessment" && (
                  <>
                    <dt className="text-muted-foreground">{t("wizard.itemTypes")}</dt>
                    <dd>{itemTypes.length ? itemTypes.map((it) => tx(`itemTypes.${it}`)).join(", ") : "—"}</dd>
                    <dt className="text-muted-foreground">{t("wizard.difficulty")}</dt>
                    <dd>
                      {t("wizard.easy")} {mix.easy}% · {t("wizard.medium")} {mix.medium}% · {t("wizard.hard")} {mix.hard}%
                    </dd>
                  </>
                )}
                <dt className="text-muted-foreground">{t("wizard.language")}</dt>
                <dd>{LANGUAGES[language] ?? language}</dd>
                {prompt && (
                  <>
                    <dt className="text-muted-foreground">{t("wizard.prompt")}</dt>
                    <dd className="whitespace-pre-wrap">{prompt}</dd>
                  </>
                )}
              </dl>
            </div>
          )}
        </CardContent>
      </Card>

      <div className="mt-4 flex justify-between">
        <Button variant="outline" onClick={() => setStep((s) => s - 1)} disabled={step === 0}>
          <ArrowLeft /> {t("common.back")}
        </Button>
        {step < 3 ? (
          <Button onClick={() => setStep((s) => s + 1)} disabled={!canNext}>
            {t("common.next")} <ArrowRight />
          </Button>
        ) : (
          <Button size="lg" onClick={start} disabled={busy}>
            {busy ? <Loader2 className="animate-spin" /> : <Sparkles />}
            {busy ? t("wizard.starting") : t("wizard.start")}
          </Button>
        )}
      </div>
      <BankPickerDialog open={bankOpen} onOpenChange={setBankOpen} initial={bankIds} onConfirm={setBankIds} />
    </>
  );
}

function DifficultyMixer({
  value,
  onChange,
}: {
  value: { easy: number; medium: number; hard: number };
  onChange: (v: { easy: number; medium: number; hard: number }) => void;
}) {
  const { t } = useI18n();
  // two handles split 0-100 into easy | medium | hard
  const a = value.easy;
  const b = value.easy + value.medium;
  return (
    <div className="space-y-2">
      <Slider
        min={0}
        max={100}
        step={5}
        value={[a, b]}
        onValueChange={(v) => {
          const [x, y] = Array.isArray(v) ? v : [v, v];
          onChange({ easy: x, medium: y - x, hard: 100 - y });
        }}
      />
      <div className="flex justify-between text-xs">
        <span className="text-[color:var(--chart-1)]">{t("wizard.easy")} {value.easy}%</span>
        <span className="text-amber-600">{t("wizard.medium")} {value.medium}%</span>
        <span className="text-[color:var(--chart-3)]">{t("wizard.hard")} {value.hard}%</span>
      </div>
    </div>
  );
}
