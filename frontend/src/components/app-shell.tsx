"use client";

import { useQueryClient } from "@tanstack/react-query";
import { BookOpen, GraduationCap, Languages, LayoutDashboard, Library, LogOut, Settings } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";

import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { LOCALES, type Locale, useI18n } from "@/i18n/provider";
import { api } from "@/lib/api";
import { useMe } from "@/lib/queries";
import { cn } from "@/lib/utils";

const NAV = [
  { href: "/dashboard", key: "nav.dashboard", icon: LayoutDashboard },
  { href: "/courses", key: "nav.courses", icon: BookOpen },
  { href: "/bank", key: "nav.bank", icon: Library },
  { href: "/settings", key: "nav.settings", icon: Settings },
] as const;

export function AppShell({ children }: { children: React.ReactNode }) {
  const { t, locale, setLocale } = useI18n();
  const pathname = usePathname();
  const router = useRouter();
  const qc = useQueryClient();
  const me = useMe();

  useEffect(() => {
    if (me.isError) router.replace(`/login?next=${encodeURIComponent(pathname)}`);
  }, [me.isError, pathname, router]);

  async function logout() {
    await api("/auth/logout", { method: "POST" }).catch(() => undefined);
    qc.clear();
    router.replace("/login");
  }

  const initials = (me.data?.full_name || me.data?.email || "?")
    .split(/\s+/)
    .map((p) => p[0])
    .slice(0, 2)
    .join("")
    .toUpperCase();

  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col bg-sidebar text-sidebar-foreground md:flex">
        <Link href="/dashboard" className="flex items-center gap-2.5 px-5 py-5">
          <div className="flex size-9 items-center justify-center rounded-lg bg-sidebar-primary text-white shadow-sm">
            <GraduationCap className="size-5" />
          </div>
          <div>
            <div className="font-semibold leading-tight tracking-tight">{t("app.name")}</div>
            <div className="text-[11px] leading-tight text-sidebar-foreground/60">AI · RAG · Lecture-grounded</div>
          </div>
        </Link>
        <nav className="flex flex-1 flex-col gap-0.5 px-3 py-2">
          {NAV.map(({ href, key, icon: Icon }) => {
            const active = pathname === href || pathname.startsWith(`${href}/`) ||
              (href === "/courses" && pathname.startsWith("/generations"));
            return (
              <Link
                key={href}
                href={href}
                className={cn(
                  "flex items-center gap-3 rounded-md px-3 py-2 text-sm transition-colors",
                  active
                    ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground"
                    : "text-sidebar-foreground/75 hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground",
                )}
              >
                <Icon className="size-4" />
                {t(key)}
              </Link>
            );
          })}
        </nav>
        <div className="border-t border-sidebar-border p-3">
          <DropdownMenu>
            <DropdownMenuTrigger className="flex w-full items-center gap-3 rounded-md px-2 py-2 text-left hover:bg-sidebar-accent/60">
              <Avatar className="size-8">
                <AvatarFallback className="bg-sidebar-primary text-xs text-white">{initials}</AvatarFallback>
              </Avatar>
              <div className="min-w-0 flex-1">
                {me.isLoading ? (
                  <Skeleton className="h-4 w-24 bg-sidebar-accent" />
                ) : (
                  <>
                    <div className="truncate text-sm font-medium">{me.data?.full_name || me.data?.email}</div>
                    <div className="truncate text-xs text-sidebar-foreground/60">{me.data?.institution || me.data?.email}</div>
                  </>
                )}
              </div>
            </DropdownMenuTrigger>
            <DropdownMenuContent side="top" align="start" className="w-56">
              <DropdownMenuLabel className="flex items-center gap-2">
                <Languages className="size-4" /> {t("nav.language")}
              </DropdownMenuLabel>
              {(Object.keys(LOCALES) as Locale[]).map((l) => (
                <DropdownMenuItem key={l} onClick={() => setLocale(l)} className={cn(l === locale && "font-semibold")}>
                  {LOCALES[l]} {l === locale && "✓"}
                </DropdownMenuItem>
              ))}
              <DropdownMenuSeparator />
              <DropdownMenuItem onClick={logout}>
                <LogOut className="size-4" /> {t("nav.logout")}
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        {/* mobile top bar */}
        <header className="flex items-center gap-3 border-b bg-sidebar px-4 py-3 text-sidebar-foreground md:hidden">
          <GraduationCap className="size-5" />
          <span className="font-semibold">{t("app.name")}</span>
          <nav className="ml-auto flex gap-3 text-sm">
            {NAV.map(({ href, icon: Icon }) => (
              <Link key={href} href={href} aria-label={href}>
                <Icon className="size-4" />
              </Link>
            ))}
          </nav>
        </header>
        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 md:px-8 md:py-8">
          {me.isLoading ? <ShellSkeleton /> : me.data ? children : null}
        </main>
      </div>
    </div>
  );
}

function ShellSkeleton() {
  return (
    <div className="space-y-4">
      <Skeleton className="h-8 w-64" />
      <Skeleton className="h-4 w-96" />
      <div className="grid gap-4 md:grid-cols-3">
        <Skeleton className="h-32" />
        <Skeleton className="h-32" />
        <Skeleton className="h-32" />
      </div>
    </div>
  );
}

export function PageHeader({
  title,
  subtitle,
  actions,
  eyebrow,
}: {
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  actions?: React.ReactNode;
  eyebrow?: React.ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
      <div className="min-w-0">
        {eyebrow && <div className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">{eyebrow}</div>}
        <h1 className="truncate text-2xl font-semibold tracking-tight">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-muted-foreground">{subtitle}</p>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}
