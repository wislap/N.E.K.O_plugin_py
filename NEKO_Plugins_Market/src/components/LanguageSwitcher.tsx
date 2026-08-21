import { Check, Languages } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { copy, currentLocale, setLocale, type MarketLocale } from "@/i18n";

const localeOptions: Array<{ locale: MarketLocale; labelKey: "common:language.zhCN" | "common:language.enUS" }> = [
  { locale: "zh-CN", labelKey: "common:language.zhCN" },
  { locale: "en-US", labelKey: "common:language.enUS" },
];

export function LanguageSwitcher({ compact = false }: { compact?: boolean }) {
  useTranslation("common");
  const activeLocale = currentLocale();
  const activeOption = localeOptions.find(({ locale }) => locale === activeLocale) ?? localeOptions[0];

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size={compact ? "icon" : "sm"}
          aria-label={copy("common:language.label")}
          title={copy("common:language.label")}
          className="shrink-0 rounded-full border border-border bg-background/70 text-foreground transition-colors hover:bg-muted hover:text-foreground dark:hover:bg-muted"
        >
          <Languages className="h-4 w-4" />
          {!compact && <span>{copy(activeOption.labelKey)}</span>}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-40">
        {localeOptions.map(({ locale, labelKey }) => (
          <DropdownMenuItem
            key={locale}
            className="flex cursor-pointer items-center justify-between gap-3"
            onSelect={() => void setLocale(locale)}
          >
            <span>{copy(labelKey)}</span>
            {locale === activeLocale && <Check className="h-4 w-4" />}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
