import { act, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it } from "vitest"

import { accentThemes } from "@/components/accent-theme-context"
import { AccentThemeProvider } from "@/components/accent-theme-provider"
import { useAccentTheme } from "@/hooks/use-accent-theme"

function AccentProbe() {
  const { accentTheme, setAccentTheme } = useAccentTheme()
  return (
    <div>
      <span data-testid="accent">{accentTheme}</span>
      {accentThemes.map((item) => (
        <button key={item.value} onClick={() => setAccentTheme(item.value)}>
          {item.name}
        </button>
      ))}
    </div>
  )
}

describe("AccentThemeProvider", () => {
  it("applies default blue accent class and switches cleanly between all accents", async () => {
    const user = userEvent.setup()
    render(
      <AccentThemeProvider>
        <AccentProbe />
      </AccentThemeProvider>
    )

    expect(screen.getByTestId("accent")).toHaveTextContent("blue")
    expect(document.documentElement).toHaveClass("theme-blue")

    for (const item of accentThemes) {
      await user.click(screen.getByRole("button", { name: item.name }))
      expect(screen.getByTestId("accent")).toHaveTextContent(item.value)
      expect(document.documentElement).toHaveClass(`theme-${item.value}`)

      for (const other of accentThemes) {
        if (other.value !== item.value) {
          expect(document.documentElement).not.toHaveClass(
            `theme-${other.value}`
          )
        }
      }
    }
  })

  it("persists accent theme and restores on remount", async () => {
    const user = userEvent.setup()
    const { unmount } = render(
      <AccentThemeProvider>
        <AccentProbe />
      </AccentThemeProvider>
    )

    await user.click(screen.getByRole("button", { name: "Green" }))
    expect(window.localStorage.getItem("accent-theme")).toBe("green")

    unmount()
    document.documentElement.className = ""

    render(
      <AccentThemeProvider>
        <AccentProbe />
      </AccentThemeProvider>
    )

    expect(screen.getByTestId("accent")).toHaveTextContent("green")
    expect(document.documentElement).toHaveClass("theme-green")
  })

  it("falls back to default accent when stored value is invalid", () => {
    window.localStorage.setItem("accent-theme", "invalid-accent")

    render(
      <AccentThemeProvider>
        <AccentProbe />
      </AccentThemeProvider>
    )

    expect(screen.getByTestId("accent")).toHaveTextContent("blue")
    expect(document.documentElement).toHaveClass("theme-blue")
  })

  it("syncs accent theme across tabs via storage event", () => {
    render(
      <AccentThemeProvider>
        <AccentProbe />
      </AccentThemeProvider>
    )

    act(() => {
      window.dispatchEvent(
        new StorageEvent("storage", {
          key: "accent-theme",
          newValue: "zinc",
          storageArea: window.localStorage,
        })
      )
    })

    expect(screen.getByTestId("accent")).toHaveTextContent("zinc")
    expect(document.documentElement).toHaveClass("theme-zinc")
  })
})
