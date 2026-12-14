"use client";

import { useQueryClient } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useI18n } from "@/i18n/provider";
import { api, ApiError } from "@/lib/api";
import { qk } from "@/lib/queries";
import type { User } from "@/lib/types";

export function AuthForm({ mode }: { mode: "login" | "register" }) {
  const { t, locale, setLocale } = useI18n();
  const router = useRouter();
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    const f = new FormData(e.currentTarget);
    try {
      const body =
        mode === "login"
          ? { email: f.get("email"), password: f.get("password") }
          : {
              email: f.get("email"),
              password: f.get("password"),
              full_name: f.get("full_name"),
              institution: f.get("institution"),
              locale,
            };
      const res = await api<{ user: User }>(`/auth/${mode}`, { method: "POST", json: body });
      qc.setQueryData(qk.me, res.user);
      if (res.user.locale && res.user.locale !== locale && mode === "login") setLocale(res.user.locale);
      const next = new URLSearchParams(window.location.search).get("next");
      router.replace(next && next.startsWith("/") && !next.startsWith("//") ? next : "/dashboard");
    } catch (err) {
      setError(err instanceof ApiError && err.status === 401 ? t("auth.invalid") : (err as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="w-full max-w-sm">
      <h1 className="text-2xl font-semibold tracking-tight">
        {mode === "login" ? t("auth.welcome") : t("auth.register")}
      </h1>
      <p className="mt-1 text-sm text-muted-foreground">
        {mode === "login" ? t("auth.welcomeSub") : t("auth.createSub")}
      </p>
      <form onSubmit={onSubmit} className="mt-8 space-y-4">
        {mode === "register" && (
          <>
            <div className="space-y-1.5">
              <Label htmlFor="full_name">{t("auth.fullName")}</Label>
              <Input id="full_name" name="full_name" autoComplete="name" placeholder="Prof. Dr. Ada Lovelace" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="institution">{t("auth.institution")}</Label>
              <Input id="institution" name="institution" autoComplete="organization" />
            </div>
          </>
        )}
        <div className="space-y-1.5">
          <Label htmlFor="email">{t("auth.email")}</Label>
          <Input id="email" name="email" type="email" required autoComplete="email" />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="password">{t("auth.password")}</Label>
          <Input
            id="password"
            name="password"
            type="password"
            required
            minLength={mode === "register" ? 10 : 1}
            autoComplete={mode === "login" ? "current-password" : "new-password"}
          />
          {mode === "register" && <p className="text-xs text-muted-foreground">{t("auth.passwordHint")}</p>}
        </div>
        {error && (
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        <Button type="submit" className="h-10 w-full" disabled={busy}>
          {busy && <Loader2 className="animate-spin" />}
          {mode === "login" ? t("auth.login") : t("auth.register")}
        </Button>
      </form>
      <p className="mt-6 text-center text-sm text-muted-foreground">
        {mode === "login" ? t("auth.noAccount") : t("auth.haveAccount")}{" "}
        <Link className="font-medium text-primary hover:underline" href={mode === "login" ? "/register" : "/login"}>
          {mode === "login" ? t("auth.register") : t("auth.login")}
        </Link>
      </p>
    </div>
  );
}
