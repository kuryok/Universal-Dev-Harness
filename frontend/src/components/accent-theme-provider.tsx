import * as React from "react"

import {
  AccentThemeProviderContext,
  accentThemes,
  type AccentTheme,
} from "@/components/accent-theme-context"

type AccentThemeProviderProps = {
  children: React.ReactNode
  defaultTheme?: AccentTheme
  storageKey?: string
}

function isAccentTheme(value: string | null): value is AccentTheme {
  return accentThemes.some((theme) => theme.value === value)
}

function readStorage(key: string): string | null {
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

function writeStorage(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    // Ignore storage errors in restricted browsing contexts.
  }
}

export function AccentThemeProvider({
  children,
  defaultTheme = "blue",
  storageKey = "accent-theme",
}: AccentThemeProviderProps) {
  const [accentTheme, setAccentThemeState] = React.useState<AccentTheme>(() => {
    const storedTheme = readStorage(storageKey)

    if (isAccentTheme(storedTheme)) {
      return storedTheme
    }

    return defaultTheme
  })

  const setAccentTheme = React.useCallback(
    (nextTheme: AccentTheme) => {
      writeStorage(storageKey, nextTheme)
      setAccentThemeState(nextTheme)
    },
    [storageKey]
  )

  React.useEffect(() => {
    const root = document.documentElement

    for (const theme of accentThemes) {
      root.classList.remove(`theme-${theme.value}`)
    }

    root.classList.add(`theme-${accentTheme}`)
  }, [accentTheme])

  React.useEffect(() => {
    const handleStorageChange = (event: StorageEvent) => {
      if (event.storageArea !== window.localStorage) {
        return
      }

      if (event.key !== storageKey) {
        return
      }

      if (isAccentTheme(event.newValue)) {
        setAccentThemeState(event.newValue)
        return
      }

      setAccentThemeState(defaultTheme)
    }

    window.addEventListener("storage", handleStorageChange)

    return () => {
      window.removeEventListener("storage", handleStorageChange)
    }
  }, [defaultTheme, storageKey])

  const value = React.useMemo(
    () => ({
      accentTheme,
      setAccentTheme,
    }),
    [accentTheme, setAccentTheme]
  )

  return (
    <AccentThemeProviderContext.Provider value={value}>
      {children}
    </AccentThemeProviderContext.Provider>
  )
}
