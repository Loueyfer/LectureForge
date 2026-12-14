"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import de from "./de";
import en, { type Messages } from "./en";

export const LOCALES = { en: "English", de: "Deutsch" } as const;
export type Locale = keyof typeof LOCALES;
const CATALOGS: Record<Locale, Messages> = { en, de };
const STORAGE_KEY = "lf-locale";

type Leaves<T> = {
  [K in keyof T & string]: T[K] extends string ? K : `${K}.${Leaves<T[K]>}`;
}[keyof T & string];
export type MessageKey = Leaves<Messages>;

type Ctx = {
  locale: Locale;
  setLocale: (l: Locale) => void;
  t: (key: MessageKey, vars?: Record<string, string | number>) => string;
  /** Lookup for dynamic keys (e.g. item types coming from the API); returns the fallback if missing. */
  tx: (key: string, fallback?: string) => string;
};

const I18nContext = createContext<Ctx | null>(null);

function lookup(messages: Messages, key: string): string | undefined {
  let cur: unknown = messages;
  for (const part of key.split(".")) {
    if (cur && typeof cur === "object" && part in cur) cur = (cur as Record<string, unknown>)[part];
    else return undefined;
  }
  return typeof cur === "string" ? cur : undefined;
}

export function I18nProvider({ children }: { children: React.ReactNode }) {
  const [locale, setLocaleState] = useState<Locale>("en");

  useEffect(() => {
    const stored = localStorage.getItem(STORAGE_KEY) as Locale | null;
    const initial = stored && stored in CATALOGS ? stored : navigator.language.startsWith("de") ? "de" : "en";
    // eslint-disable-next-line react-hooks/set-state-in-effect -- locale is only known on the client
    setLocaleState(initial);
  }, []);

  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);

  const setLocale = useCallback((l: Locale) => {
    localStorage.setItem(STORAGE_KEY, l);
    setLocaleState(l);
  }, []);

  const value = useMemo<Ctx>(() => {
    const messages = CATALOGS[locale];
    const t = (key: MessageKey, vars?: Record<string, string | number>) => {
      let s = lookup(messages, key) ?? lookup(en, key) ?? key;
      if (vars) for (const [k, v] of Object.entries(vars)) s = s.replaceAll(`{${k}}`, String(v));
      return s;
    };
    const tx = (key: string, fallback?: string) => lookup(messages, key) ?? lookup(en, key) ?? fallback ?? key;
    return { locale, setLocale, t, tx };
  }, [locale, setLocale]);

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): Ctx {
  const ctx = useContext(I18nContext);
  if (!ctx) throw new Error("useI18n must be used inside I18nProvider");
  return ctx;
}
