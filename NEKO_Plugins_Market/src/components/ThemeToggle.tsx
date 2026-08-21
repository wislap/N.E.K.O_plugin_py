import { Moon, Sun } from 'lucide-react';
import { useTheme } from 'next-themes';
import { Button } from '@/components/ui/button';
import { copy } from '@/i18n';

export function ThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme();
  const isDark = resolvedTheme === 'dark';
  const nextThemeLabel = isDark
    ? copy('common:theme.switchToLight')
    : copy('common:theme.switchToDark');

  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      aria-label={nextThemeLabel}
      title={nextThemeLabel}
      className="shrink-0 rounded-full border border-border bg-background/70 text-foreground transition-colors hover:bg-muted hover:text-foreground dark:hover:bg-muted"
      onClick={() => setTheme(isDark ? 'light' : 'dark')}
    >
      {isDark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
    </Button>
  );
}
