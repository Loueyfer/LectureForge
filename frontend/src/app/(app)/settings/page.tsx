"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Cpu, Loader2, RefreshCw } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { PageHeader } from "@/components/app-shell";
import { SimpleSelect } from "@/components/simple-select";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { LOCALES, type Locale, useI18n } from "@/i18n/provider";
import { api } from "@/lib/api";
import { qk, useMe, useStats } from "@/lib/queries";
import type { Job, User } from "@/lib/types";

type ModelsStatus = {
  providers: Record<string, { configured: boolean; reachable: boolean; models?: string[]; error?: string }>;
  agents: Record<string, { chain: string; model: string; fallback: string | null }>;
  embeddings: { backend: string; model: string };
  reranker: { backend: string; model: string };
};

export default function SettingsPage() {
  const { t, locale, setLocale } = useI18n();
  const qc = useQueryClient();
  const me = useMe();
  const stats = useStats();
  const models = useQuery({ queryKey: qk.models, queryFn: () => api<ModelsStatus>("/system/models") });
  const [busy, setBusy] = useState(false);

  async function saveProfile(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    setBusy(true);
    try {
      const u = await api<User>("/auth/me", {
        method: "PATCH",
        json: { full_name: f.get("full_name"), institution: f.get("institution"), locale },
      });
      qc.setQueryData(qk.me, u);
      toast.success(t("common.saved"));
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function reembed() {
    await api<Job>("/lectures/reembed", { method: "POST" });
    toast.success(t("course.reembedDone"));
  }

  return (
    <>
      <PageHeader title={t("settings.title")} />
      <div className="grid gap-6 lg:grid-cols-[1fr_1.4fr]">
        <Card>
          <CardHeader>
            <CardTitle>{t("settings.profile")}</CardTitle>
          </CardHeader>
          <CardContent>
            {me.data && (
              <form onSubmit={saveProfile} className="space-y-4">
                <div className="space-y-1.5">
                  <Label>{t("auth.email")}</Label>
                  <Input value={me.data.email} disabled />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="fn">{t("auth.fullName")}</Label>
                  <Input id="fn" name="full_name" defaultValue={me.data.full_name} />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="inst">{t("auth.institution")}</Label>
                  <Input id="inst" name="institution" defaultValue={me.data.institution} />
                </div>
                <div className="space-y-1.5">
                  <Label>{t("settings.interfaceLanguage")}</Label>
                  <SimpleSelect
                    value={locale}
                    onChange={(v) => setLocale(v as Locale)}
                    options={(Object.keys(LOCALES) as Locale[]).map((l) => ({ value: l, label: LOCALES[l] }))}
                  />
                </div>
                <Button type="submit" disabled={busy}>
                  {busy && <Loader2 className="animate-spin" />} {t("common.save")}
                </Button>
              </form>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Cpu className="size-4" /> {t("settings.models")}
            </CardTitle>
            <CardDescription>{t("settings.modelsSub")}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {models.isLoading && <Skeleton className="h-40" />}
            {models.data && (
              <>
                <div className="flex flex-wrap gap-2">
                  {Object.entries(models.data.providers).map(([name, p]) => (
                    <Badge
                      key={name}
                      variant="outline"
                      className={
                        !p.configured
                          ? "text-muted-foreground"
                          : p.reachable
                            ? "border-success/40 bg-success/10 text-success"
                            : "border-destructive/40 bg-destructive/10 text-destructive"
                      }
                    >
                      {name}: {!p.configured ? t("settings.notConfigured") : p.reachable ? t("settings.reachable") : t("settings.unreachable")}
                    </Badge>
                  ))}
                  <Badge variant="outline">
                    {t("settings.embeddings")}: {models.data.embeddings.model}
                  </Badge>
                  <Badge variant="outline">
                    {t("settings.reranker")}: {models.data.reranker.backend === "none" ? "—" : models.data.reranker.model}
                  </Badge>
                </div>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t("settings.agent")}</TableHead>
                      <TableHead>{t("settings.chain")}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {Object.entries(models.data.agents).map(([agent, a]) => (
                      <TableRow key={agent}>
                        <TableCell className="font-medium">{agent}</TableCell>
                        <TableCell className="font-mono text-xs">{a.chain}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                <Button variant="outline" size="sm" onClick={reembed}>
                  <RefreshCw /> {t("course.reembed")}
                </Button>
              </>
            )}
          </CardContent>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>{t("settings.usage")}</CardTitle>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>{t("settings.agent")}</TableHead>
                  <TableHead>{t("settings.provider")}</TableHead>
                  <TableHead className="text-right">{t("settings.calls")}</TableHead>
                  <TableHead className="text-right">{t("settings.tokensIn")}</TableHead>
                  <TableHead className="text-right">{t("settings.tokensOut")}</TableHead>
                  <TableHead className="text-right">{t("settings.failures")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {stats.data?.usage.map((u) => (
                  <TableRow key={`${u.agent}-${u.model}`}>
                    <TableCell className="font-medium">{u.agent}</TableCell>
                    <TableCell className="font-mono text-xs">{u.provider}:{u.model}</TableCell>
                    <TableCell className="text-right tabular-nums">{u.calls}</TableCell>
                    <TableCell className="text-right tabular-nums">{u.prompt_tokens.toLocaleString()}</TableCell>
                    <TableCell className="text-right tabular-nums">{u.completion_tokens.toLocaleString()}</TableCell>
                    <TableCell className="text-right tabular-nums">{u.failures}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      </div>
    </>
  );
}
