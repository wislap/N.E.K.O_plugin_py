import i18next, { type TOptions } from "i18next";
import { initReactI18next } from "react-i18next";

import adminEnUS from "./locales/en-US/admin.json" with { type: "json" };
import catalogEnUS from "./locales/en-US/catalog.json" with { type: "json" };
import commonEnUS from "./locales/en-US/common.json" with { type: "json" };
import errorsEnUS from "./locales/en-US/errors.json" with { type: "json" };
import reviewEnUS from "./locales/en-US/review.json" with { type: "json" };
import submissionEnUS from "./locales/en-US/submission.json" with { type: "json" };
import adminZhCN from "./locales/zh-CN/admin.json" with { type: "json" };
import catalogZhCN from "./locales/zh-CN/catalog.json" with { type: "json" };
import commonZhCN from "./locales/zh-CN/common.json" with { type: "json" };
import errorsZhCN from "./locales/zh-CN/errors.json" with { type: "json" };
import reviewZhCN from "./locales/zh-CN/review.json" with { type: "json" };
import submissionZhCN from "./locales/zh-CN/submission.json" with { type: "json" };
import {
  DEFAULT_LOCALE,
  LOCALE_STORAGE_KEY,
  normalizeLocale,
  resolveInitialLocale,
  type MarketLocale,
} from "./locale.js";

const resources = {
  "zh-CN": {
    common: commonZhCN,
    catalog: catalogZhCN,
    submission: submissionZhCN,
    review: reviewZhCN,
    admin: adminZhCN,
    errors: errorsZhCN,
  },
  "en-US": {
    common: commonEnUS,
    catalog: catalogEnUS,
    submission: submissionEnUS,
    review: reviewEnUS,
    admin: adminEnUS,
    errors: errorsEnUS,
  },
} as const;

type LeafKeys<T> = T extends string
  ? never
  : {
      [Key in keyof T & string]: T[Key] extends string
        ? Key
        : `${Key}.${LeafKeys<T[Key]>}`;
    }[keyof T & string];

export type TranslationKey = {
  [Namespace in keyof (typeof resources)["zh-CN"]]:
    `${Namespace & string}:${LeafKeys<(typeof resources)["zh-CN"][Namespace]>}`;
}[keyof (typeof resources)["zh-CN"]];

function browserLocale(): MarketLocale {
  if (typeof window === "undefined") return DEFAULT_LOCALE;
  return resolveInitialLocale({
    stored: window.localStorage.getItem(LOCALE_STORAGE_KEY),
    browser: window.navigator.languages.length
      ? window.navigator.languages
      : [window.navigator.language],
  });
}

function applyDocumentLocale(locale: MarketLocale) {
  if (typeof document === "undefined") return;
  document.documentElement.lang = locale;
  document.title = i18next.t("app.title", { ns: "common", lng: locale });
}

function initializeRuntime() {
  if (!i18next.isInitialized) {
    return i18next.use(initReactI18next).init({
      resources,
      lng: browserLocale(),
      fallbackLng: DEFAULT_LOCALE,
      supportedLngs: ["zh-CN", "en-US"],
      defaultNS: "common",
      fallbackNS: "common",
      interpolation: { escapeValue: false },
      returnNull: false,
      initAsync: false,
      react: { useSuspense: false },
    });
  }
  return Promise.resolve(i18next.t.bind(i18next));
}

const runtimeInitialization = initializeRuntime();

export async function initializeI18n() {
  await runtimeInitialization;
  applyDocumentLocale(currentLocale());
  return i18next;
}

export function currentLocale(): MarketLocale {
  return normalizeLocale(i18next.resolvedLanguage) ?? DEFAULT_LOCALE;
}

export async function setLocale(locale: MarketLocale) {
  if (typeof window !== "undefined") {
    window.localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  }
  await i18next.changeLanguage(locale);
  applyDocumentLocale(locale);
}

export function copy(key: TranslationKey, options?: TOptions): string {
  return i18next.t(key, options as never) as unknown as string;
}

const DOCS_URLS: Record<MarketLocale, string> = {
  "zh-CN": "https://project-neko.online/zh-CN/plugins/",
  "en-US": "https://project-neko.online/plugins/",
};

export function docsUrl(): string {
  return DOCS_URLS[currentLocale()] ?? DOCS_URLS[DEFAULT_LOCALE];
}

export { i18next };
export type { MarketLocale } from "./locale.js";
