import type { Theme } from "@/components/theme-context"
import { useTheme } from "@/hooks/use-theme"

export function ModeToggle() {
  const { theme, setTheme } = useTheme()

  return (
    <label className="grid gap-1 text-sm">
      Aparência
      <select
        value={theme}
        onChange={(event) => setTheme(event.currentTarget.value as Theme)}
      >
        <option value="light">Clara</option>
        <option value="dark">Escura</option>
        <option value="system">Sistema</option>
      </select>
    </label>
  )
}
