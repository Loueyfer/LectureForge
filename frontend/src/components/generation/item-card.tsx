"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  BadgeCheck,
  Check,
  ChevronDown,
  Copy,
  Library,
  Loader2,
  MoreHorizontal,
  Pencil,
  Plus,
  ShieldAlert,
  Trash2,
  Undo2,
  Wand2,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { DifficultyBadge } from "@/components/bits";
import { ConfirmDialog } from "@/components/confirm";
import { JobSteps } from "@/components/job-progress";
import { Markdown } from "@/components/markdown";
import { RichEditor } from "@/components/rich-editor";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useI18n } from "@/i18n/provider";
import { api } from "@/lib/api";
import { qk, useJob, useUpdateItem } from "@/lib/queries";
import type { Item, Job, Option } from "@/lib/types";
import { cn } from "@/lib/utils";

import { Citations } from "./citations";
import { RegenerateDialog } from "./regenerate-dialog";

const CLOSED = new Set(["multiple_choice", "multiple_select", "true_false"]);

export function ItemCard({
  item,
  number,
  generationId,
  onMove,
  isFirst,
  isLast,
}: {
  item: Item;
  number: number;
  generationId: string;
  onMove: (dir: -1 | 1) => void;
  isFirst: boolean;
  isLast: boolean;
}) {
  const { t, tx } = useI18n();
  const qc = useQueryClient();
  const update = useUpdateItem(generationId);
  const [editing, setEditing] = useState(false);
  const [showKey, setShowKey] = useState(false);
  const [regenOpen, setRegenOpen] = useState(false);
  const [confirm, setConfirm] = useState(false);
  // the running regeneration lives in the query cache so it survives tab switches (cards unmount)
  const regenKey = ["regen-job", item.id] as const;
  const jobId = useQuery({ queryKey: regenKey, queryFn: () => null as string | null, enabled: false, initialData: null }).data;
  const setJobId = (id: string | null) => qc.setQueryData(regenKey, id);
  const job = useJob(jobId);
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved">("idle");
  const pending = useRef<Partial<Item>>({});
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // when a regeneration finishes, refresh the generation
  useEffect(() => {
    const s = job.data?.status;
    if (s === "succeeded" || s === "failed" || s === "cancelled") {
      if (s === "failed") toast.error(job.data?.error ?? t("common.error"));
      qc.invalidateQueries({ queryKey: qk.generation(generationId) });
      qc.setQueryData(["regen-job", item.id], null); // job finished, stop tracking it
    }
  }, [job.data?.status, job.data?.error, generationId, qc, t, item.id]);

  function save(patch: Partial<Item>) {
    pending.current = { ...pending.current, ...patch };
    setSaveState("saving");
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      const body = pending.current;
      pending.current = {};
      try {
        await update.mutateAsync({ id: item.id, patch: body });
        setSaveState("saved");
      } catch (e) {
        toast.error((e as Error).message);
        setSaveState("idle");
      }
    }, 700);
  }

  async function regenerate(instruction: string) {
    const j = await api<Job>(`/items/${item.id}/regenerate`, { method: "POST", json: { instruction } });
    setJobId(j.id);
  }
  async function revert() {
    await api(`/items/${item.id}/revert`, { method: "POST" }).catch((e) => toast.error(e.message));
    qc.invalidateQueries({ queryKey: qk.generation(generationId) });
  }
  async function toBank() {
    try {
      await api("/bank", { method: "POST", json: { item_id: item.id, tags: [] } });
      toast.success(t("review.savedToBank"));
      qc.invalidateQueries({ queryKey: ["bank"] });
    } catch (e) {
      toast.error((e as Error).message);
    }
  }
  async function remove() {
    await api(`/items/${item.id}`, { method: "DELETE" }).catch((e) => toast.error(e.message));
    qc.invalidateQueries({ queryKey: qk.generation(generationId) });
  }

  const v = item.validation ?? {};
  const isQuestion = item.kind === "question";
  const regenerating = !!jobId;

  return (
    <Card className={cn("overflow-hidden transition-shadow", item.status === "flagged" && "border-amber-400/60", editing && "ring-2 ring-primary/30")}>
      <CardContent className="space-y-3">
        {/* header */}
        <div className="flex flex-wrap items-center gap-2">
          <span className="flex size-7 items-center justify-center rounded-md bg-primary text-sm font-semibold text-primary-foreground">
            {number}
          </span>
          <span className="text-sm font-medium">{tx(`itemTypes.${item.item_type}`, item.item_type)}</span>
          {item.topic && <span className="truncate text-sm text-muted-foreground">· {item.topic}</span>}
          <div className="ml-auto flex flex-wrap items-center gap-1.5">
            {isQuestion && <StatusBadges item={item} />}
            {isQuestion && <DifficultyBadge value={item.difficulty} />}
            {isQuestion && (
              <Badge variant="outline" className="capitalize">
                {tx(`bloom.${item.bloom_level}`, item.bloom_level)}
              </Badge>
            )}
            {isQuestion &&
              (editing ? (
                <Input
                  type="number"
                  min={0}
                  step={0.5}
                  defaultValue={item.points}
                  className="h-7 w-20"
                  onChange={(e) => save({ points: Number(e.target.value) })}
                />
              ) : (
                <Badge variant="secondary" className="tabular-nums">
                  {item.points} {t("common.points")}
                </Badge>
              ))}
            {saveState !== "idle" && (
              <span className="text-xs text-muted-foreground">
                {saveState === "saving" ? t("common.saving") : t("common.saved")}
              </span>
            )}
            <Button
              variant={editing ? "default" : "ghost"}
              size="icon-sm"
              onClick={() => setEditing((e) => !e)}
              aria-label={t("common.edit")}
            >
              {editing ? <Check /> : <Pencil />}
            </Button>
            <Button variant="ghost" size="icon-sm" onClick={() => setRegenOpen(true)} disabled={regenerating} aria-label={t("review.regenerate")}>
              {regenerating ? <Loader2 className="animate-spin" /> : <Wand2 />}
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger render={<Button variant="ghost" size="icon-sm" aria-label={t("common.actions")} />}>
                <MoreHorizontal />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-56">
                {isQuestion && (
                  <DropdownMenuItem onClick={toBank}>
                    <Library /> {t("review.saveToBank")}
                  </DropdownMenuItem>
                )}
                {item.history_count > 0 && (
                  <DropdownMenuItem onClick={revert}>
                    <Undo2 /> {t("review.revert")}
                  </DropdownMenuItem>
                )}
                <DropdownMenuItem onClick={() => navigator.clipboard.writeText(item.question)}>
                  <Copy /> {t("common.copy")}
                </DropdownMenuItem>
                <DropdownMenuItem disabled={isFirst} onClick={() => onMove(-1)}>
                  <ArrowUp /> {t("review.moveUp")}
                </DropdownMenuItem>
                <DropdownMenuItem disabled={isLast} onClick={() => onMove(1)}>
                  <ArrowDown /> {t("review.moveDown")}
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem variant="destructive" onClick={() => setConfirm(true)}>
                  <Trash2 /> {t("review.deleteItem")}
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </div>

        {regenerating && job.data && (
          <div className="rounded-lg border border-primary/30 bg-primary/5 p-3">
            <div className="mb-2 flex items-center gap-2 text-sm font-medium text-primary">
              <Loader2 className="size-4 animate-spin" /> {t("review.regenerating")}
            </div>
            <JobSteps job={job.data} compact />
          </div>
        )}

        {/* body */}
        {item.kind === "question" && (
          <QuestionBody item={item} editing={editing} showKey={showKey || editing} save={save} />
        )}
        {item.kind === "flashcard" && (
          <TwoSided
            editing={editing}
            leftLabel={t("review.front")}
            rightLabel={t("review.back")}
            left={item.question}
            right={item.answer}
            onLeft={(question) => save({ question })}
            onRight={(answer) => save({ answer })}
          />
        )}
        {item.kind === "term" && (
          <TwoSided
            editing={editing}
            leftLabel={t("review.term")}
            rightLabel={t("review.definition")}
            left={item.question}
            right={item.answer}
            onLeft={(question) => save({ question })}
            onRight={(answer) => save({ answer })}
            narrowLeft
          />
        )}
        {item.kind === "section" && <SectionBody item={item} editing={editing} save={save} />}

        {/* footer */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-3">
          <Citations citations={item.citations} />
          {isQuestion && !editing && (
            <Button variant="ghost" size="sm" onClick={() => setShowKey((s) => !s)}>
              <ChevronDown className={cn("transition-transform", showKey && "rotate-180")} />
              {t("review.answer")} & {t("review.solution")}
            </Button>
          )}
        </div>
        {(v.issues?.length ?? 0) > 0 && item.status === "flagged" && (
          <div className="rounded-md border border-amber-400/50 bg-amber-50 px-3 py-2 text-xs text-amber-900 dark:bg-amber-950/30 dark:text-amber-200">
            <div className="mb-1 flex items-center gap-1.5 font-medium">
              <AlertTriangle className="size-3.5" /> {t("review.issues")}
            </div>
            <ul className="list-disc space-y-0.5 pl-4">
              {v.issues!.map((i, k) => (
                <li key={k}>{i}</li>
              ))}
            </ul>
          </div>
        )}
      </CardContent>
      <RegenerateDialog open={regenOpen} onOpenChange={setRegenOpen} onSubmit={regenerate} />
      <ConfirmDialog open={confirm} onOpenChange={setConfirm} onConfirm={remove} />
    </Card>
  );
}

function StatusBadges({ item }: { item: Item }) {
  const { t } = useI18n();
  const v = item.validation ?? {};
  const badges: React.ReactNode[] = [];
  if (v.from_bank)
    badges.push(
      <Badge key="bank" variant="outline" className="gap-1">
        <Library className="size-3" /> {t("review.fromBank")}
      </Badge>,
    );
  else if (item.status === "flagged")
    badges.push(
      <Badge key="flag" variant="outline" className="gap-1 border-amber-400/60 bg-amber-50 text-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
        <ShieldAlert className="size-3" /> {t("review.flagged")}
      </Badge>,
    );
  else if (v.grounded !== undefined || v.solver)
    badges.push(
      <Tooltip key="ok">
        <TooltipTrigger render={<span />}>
          <Badge variant="outline" className="gap-1 border-success/40 bg-success/10 text-success">
            <BadgeCheck className="size-3" /> {t("review.verified")}
          </Badge>
        </TooltipTrigger>
        <TooltipContent>
          {v.grounded ? t("review.grounded") : t("review.notGrounded")} ·{" "}
          {v.solver?.agrees === false ? t("review.solverDisagrees") : t("review.solverAgrees")}
        </TooltipContent>
      </Tooltip>,
    );
  if (item.duplicate?.kind)
    badges.push(
      <Tooltip key="dup">
        <TooltipTrigger render={<span />}>
          <Badge variant="outline" className="gap-1 border-violet-400/50 bg-violet-50 text-violet-800 dark:bg-violet-950/40 dark:text-violet-200">
            <Copy className="size-3" />
            {item.duplicate.kind === "bank"
              ? t("review.duplicateBank", { sim: `${Math.round((item.duplicate.similarity ?? 0) * 100)}%` })
              : t("review.duplicateInternal", { sim: `${Math.round((item.duplicate.similarity ?? 0) * 100)}%` })}
          </Badge>
        </TooltipTrigger>
        <TooltipContent className="max-w-sm">{item.duplicate.question}</TooltipContent>
      </Tooltip>,
    );
  return <>{badges}</>;
}

function QuestionBody({
  item,
  editing,
  showKey,
  save,
}: {
  item: Item;
  editing: boolean;
  showKey: boolean;
  save: (p: Partial<Item>) => void;
}) {
  const { t } = useI18n();
  const closed = CLOSED.has(item.item_type);
  return (
    <div className="space-y-3">
      {editing ? (
        <RichEditor value={item.question} onChange={(question) => save({ question })} placeholder={t("review.question")} />
      ) : (
        <Markdown className="text-[0.95rem]">{item.question}</Markdown>
      )}
      {closed && (
        <OptionsEditor key={`${item.id}-${editing}`} item={item} editing={editing} save={save} showKey={showKey} />
      )}
      {showKey && (
        <div className="space-y-3 rounded-lg bg-muted/50 p-3">
          {(!closed || editing) && (
            <Field label={t("review.answer")}>
              {editing ? (
                <RichEditor minimal value={item.answer} onChange={(answer) => save({ answer })} />
              ) : (
                <Markdown>{item.answer}</Markdown>
              )}
            </Field>
          )}
          <Field label={t("review.solution")}>
            {editing ? (
              <RichEditor value={item.solution} onChange={(solution) => save({ solution })} />
            ) : (
              <Markdown>{item.solution}</Markdown>
            )}
          </Field>
          {item.rubric?.length > 0 && (
            <Field label={t("review.rubric")}>
              <table className="w-full text-xs">
                <tbody>
                  {item.rubric.map((r, i) => (
                    <tr key={i} className="border-b last:border-0">
                      <td className="py-1.5 pr-3">
                        <span className="font-medium">{r.criterion}</span>
                        {r.description && <span className="text-muted-foreground"> — {r.description}</span>}
                      </td>
                      <td className="w-14 py-1.5 text-right tabular-nums">{r.points}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Field>
          )}
        </div>
      )}
    </div>
  );
}

function OptionsEditor({ item, editing, save, showKey }: { item: Item; editing: boolean; save: (p: Partial<Item>) => void; showKey: boolean }) {
  const { t } = useI18n();
  const [opts, setOpts] = useState<Option[]>(item.options);
  const commit = (next: Option[]) => {
    setOpts(next);
    save({ options: next });
  };
  if (!editing)
    return (
      <ul className="space-y-1.5">
        {item.options.map((o) => (
          <li
            key={o.label}
            className={cn(
              "flex items-start gap-2.5 rounded-md border px-3 py-2 text-sm",
              showKey && o.correct && "border-success/50 bg-success/10",
            )}
          >
            <span className={cn("font-semibold text-muted-foreground", showKey && o.correct && "text-success")}>{o.label})</span>
            <Markdown className="flex-1">{o.text}</Markdown>
            {showKey && o.correct && <Check className="size-4 text-success" />}
          </li>
        ))}
      </ul>
    );
  return (
    <div className="space-y-1.5">
      {opts.map((o, i) => (
        <div key={i} className="flex items-center gap-2">
          <span className="w-5 text-sm font-semibold text-muted-foreground">{String.fromCharCode(65 + i)})</span>
          <Input
            value={o.text}
            onChange={(e) => commit(opts.map((x, k) => (k === i ? { ...x, text: e.target.value } : x)))}
          />
          <label className="flex items-center gap-1.5 text-xs">
            <Checkbox
              checked={o.correct}
              onCheckedChange={(c) =>
                commit(
                  opts.map((x, k) =>
                    item.item_type === "multiple_select"
                      ? k === i ? { ...x, correct: !!c } : x
                      : { ...x, correct: k === i ? !!c : false },
                  ),
                )
              }
            />
            {t("review.correct")}
          </label>
          <Button variant="ghost" size="icon-sm" onClick={() => commit(opts.filter((_, k) => k !== i))} aria-label={t("common.delete")}>
            <X />
          </Button>
        </div>
      ))}
      <Button variant="outline" size="sm" onClick={() => commit([...opts, { label: "", text: "", correct: false }])}>
        <Plus /> {t("review.addOption")}
      </Button>
    </div>
  );
}

function TwoSided({
  editing, leftLabel, rightLabel, left, right, onLeft, onRight, narrowLeft = false,
}: {
  editing: boolean; leftLabel: string; rightLabel: string; left: string; right: string;
  onLeft: (s: string) => void; onRight: (s: string) => void; narrowLeft?: boolean;
}) {
  return (
    <div className={cn("grid gap-3", narrowLeft ? "sm:grid-cols-[1fr_2fr]" : "sm:grid-cols-2")}>
      <Field label={leftLabel} boxed>
        {editing ? <RichEditor minimal value={left} onChange={onLeft} /> : <Markdown className="font-medium">{left}</Markdown>}
      </Field>
      <Field label={rightLabel} boxed>
        {editing ? <RichEditor minimal value={right} onChange={onRight} /> : <Markdown>{right}</Markdown>}
      </Field>
    </div>
  );
}

function SectionBody({ item, editing, save }: { item: Item; editing: boolean; save: (p: Partial<Item>) => void }) {
  const { t } = useI18n();
  return (
    <div className="space-y-3">
      {editing ? (
        <>
          <Input defaultValue={item.topic} onChange={(e) => save({ topic: e.target.value })} className="font-medium" />
          <RichEditor value={item.question} onChange={(question) => save({ question })} />
        </>
      ) : (
        <Markdown>{item.question}</Markdown>
      )}
      {(item.extra?.key_terms?.length ?? 0) > 0 && (
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="font-medium text-muted-foreground">{t("review.keyTerms")}:</span>
          {item.extra.key_terms!.map((k) => (
            <Badge key={k} variant="secondary">{k}</Badge>
          ))}
        </div>
      )}
      {(item.extra?.practice?.length ?? 0) > 0 && (
        <Field label={t("review.practice")}>
          <ol className="list-decimal space-y-2 pl-5 text-sm">
            {item.extra.practice!.map((p, i) => (
              <li key={i}>
                <Markdown>{p.question}</Markdown>
                <Markdown className="text-muted-foreground">{p.answer}</Markdown>
              </li>
            ))}
          </ol>
        </Field>
      )}
    </div>
  );
}

function Field({ label, children, boxed = false }: { label: string; children: React.ReactNode; boxed?: boolean }) {
  return (
    <div className={cn(boxed && "rounded-lg border bg-muted/30 p-3")}>
      <div className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</div>
      {children}
    </div>
  );
}
