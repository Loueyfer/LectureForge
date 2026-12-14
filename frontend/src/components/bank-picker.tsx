"use client";

import { Search } from "lucide-react";
import { useMemo, useState } from "react";

import { DifficultyBadge } from "@/components/bits";
import { Markdown } from "@/components/markdown";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useI18n } from "@/i18n/provider";
import { useBank } from "@/lib/queries";

export function BankPickerDialog({
  open,
  onOpenChange,
  initial = [],
  onConfirm,
  courseId,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  initial?: string[];
  onConfirm: (ids: string[]) => void;
  courseId?: string;
}) {
  const { t, tx } = useI18n();
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState<string[]>(initial);
  const params = useMemo(() => {
    const p = new URLSearchParams();
    if (q) p.set("q", q);
    if (courseId) p.set("course_id", courseId);
    return p;
  }, [q, courseId]);
  const bank = useBank(params);
  const toggle = (id: string) =>
    setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t("bank.pickTitle")}</DialogTitle>
        </DialogHeader>
        <div className="relative">
          <Search className="absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
          <Input className="pl-8" placeholder={t("bank.search")} value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <ScrollArea className="h-[50vh] pr-3">
          <div className="space-y-2">
            {bank.data?.length === 0 && <p className="py-8 text-center text-sm text-muted-foreground">{t("bank.empty")}</p>}
            {bank.data?.map((b) => (
              <label
                key={b.id}
                className="flex cursor-pointer gap-3 rounded-lg border p-3 hover:bg-muted/40 has-[[data-checked]]:border-primary/50 has-[[data-checked]]:bg-primary/5"
              >
                <Checkbox checked={selected.includes(b.id)} onCheckedChange={() => toggle(b.id)} className="mt-0.5" />
                <div className="min-w-0 flex-1">
                  <div className="mb-1 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                    <span>{tx(`itemTypes.${b.item_type}`, b.item_type)}</span>·<span>{b.points} {t("common.points")}</span>
                    <DifficultyBadge value={b.difficulty} />
                    {b.tags.map((tag) => (
                      <span key={tag} className="rounded bg-muted px-1.5">#{tag}</span>
                    ))}
                  </div>
                  <Markdown className="line-clamp-3">{b.question}</Markdown>
                </div>
              </label>
            ))}
          </div>
        </ScrollArea>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            {t("common.cancel")}
          </Button>
          <Button
            disabled={selected.length === 0}
            onClick={() => {
              onConfirm(selected);
              onOpenChange(false);
            }}
          >
            {t("bank.add", { n: selected.length })}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
