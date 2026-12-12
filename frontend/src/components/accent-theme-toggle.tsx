import {
  accentThemes,
  type AccentTheme,
} from "@/components/accent-theme-context"
import { useAccentTheme } from "@/hooks/use-accent-theme"

const labels: Record<AccentTheme, string> = {
  blue: "Azul",
  zinc: "Cinza",
  green: "Verde",
  rose: "Rosa",
}

export function AccentThemeToggle() {
  const { accentTheme, setAccentTheme } = useAccentTheme()

  return (
    <label className="grid gap-1 text-sm">
      Cor de destaque
      <select
        value={accentTheme}
        onChange={(event) =>
          setAccentTheme(event.currentTarget.value as AccentTheme)
        }
      >
        {accentThemes.map(({ value }) => (
          <option key={value} value={value}>
            {labels[value]}
          </option>
        ))}
      </select>
    </label>
  )
}
