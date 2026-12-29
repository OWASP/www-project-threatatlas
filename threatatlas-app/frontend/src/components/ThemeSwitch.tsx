import { useTheme } from 'next-themes';
import { Monitor, Moon, Sun } from 'lucide-react';

const THEMES = [
  { value: 'light', label: 'Light', Icon: Sun },
  { value: 'system', label: 'System', Icon: Monitor },
  { value: 'dark', label: 'Dark', Icon: Moon },
];

/** Three-way sliding switch. Native radios, so arrow keys and screen readers work. */
export default function ThemeSwitch() {
  const { theme = 'system', setTheme } = useTheme();
  const index = Math.max(0, THEMES.findIndex(t => t.value === theme));

  return (
    <fieldset className="relative flex shrink-0 rounded-full border bg-muted/50 p-0.5" aria-label="Theme">
      <span
        aria-hidden
        className="absolute left-0.5 top-0.5 h-6 w-7 rounded-full bg-background shadow-sm ring-1 ring-border transition-transform duration-200 motion-reduce:transition-none"
        style={{ transform: `translateX(${index * 100}%)` }}
      />
      {THEMES.map(({ value, label, Icon }) => (
        <label
          key={value}
          title={label}
          className="relative flex h-6 w-7 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors hover:text-foreground has-checked:text-foreground has-focus-visible:ring-2 has-focus-visible:ring-ring"
        >
          <input
            type="radio"
            name="theme"
            value={value}
            aria-label={label}
            checked={THEMES[index].value === value}
            onChange={() => setTheme(value)}
            className="sr-only"
          />
          <Icon className="h-3.5 w-3.5" />
        </label>
      ))}
    </fieldset>
  );
}
