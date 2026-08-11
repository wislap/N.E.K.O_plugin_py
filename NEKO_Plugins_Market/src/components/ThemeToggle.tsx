import { Moon, Sun } from 'lucide-react';
import { useTheme } from 'next-themes';
import { Button } from '@/components/ui/button';

export function ThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme();
  const isDark = resolvedTheme === 'dark';
  const nextThemeLabel = isDark ? '切换到白天模式' : '切换到黑夜模式';

  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      aria-label={nextThemeLabel}
      title={nextThemeLabel}
      className="shrink-0 rounded-full border border-border bg-background/70 text-foreground hover:bg-muted"
      onClick={() => setTheme(isDark ? 'light' : 'dark')}
    >
      {isDark ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
    </Button>
  );
}
