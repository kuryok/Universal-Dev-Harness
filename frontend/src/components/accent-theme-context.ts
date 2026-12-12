import { createContext } from "react"

export const accentThemes = [
  { name: "Blue", value: "blue" },
  { name: "Zinc", value: "zinc" },
  { name: "Green", value: "green" },
  { name: "Rose", value: "rose" },
] as const

export type AccentTheme = (typeof accentThemes)[number]["value"]

export type AccentThemeProviderState = {
  accentTheme: AccentTheme
  setAccentTheme: (theme: AccentTheme) => void
}

export const AccentThemeProviderContext = createContext<
  AccentThemeProviderState | undefined
>(undefined)
