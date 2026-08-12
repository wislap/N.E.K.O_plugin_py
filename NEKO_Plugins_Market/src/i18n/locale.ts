export const SUPPORTED_LOCALES = ["zh-CN", "en-US"] as const;
export type MarketLocale = (typeof SUPPORTED_LOCALES)[number];

export const DEFAULT_LOCALE: MarketLocale = "zh-CN";
export const LOCALE_STORAGE_KEY = "neko.market.locale";

export function normalizeLocale(value: string | null | undefined): MarketLocale | undefined {
  if (!value) return undefined;
  const normalized = value.trim().toLowerCase();
  if (normalized === "zh-cn" || normalized.startsWith("zh-")) return "zh-CN";
  if (normalized === "en" || normalized.startsWith("en-")) return "en-US";
  return undefined;
}

export function resolveInitialLocale({
  stored,
  browser,
}: {
  stored: string | null | undefined;
  browser: readonly string[];
}): MarketLocale {
  const storedLocale = normalizeLocale(stored);
  if (storedLocale) return storedLocale;
  for (const candidate of browser) {
    const browserLocale = normalizeLocale(candidate);
    if (browserLocale) return browserLocale;
  }
  return DEFAULT_LOCALE;
}
