import { act, fireEvent, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it } from "vitest"

import { ThemeProvider } from "@/components/theme-provider"
import { useTheme } from "@/hooks/use-theme"
import { setPrefersDark } from "@/test/setup"

function ThemeProbe() {
  const { theme, resolvedTheme, setTheme } = useTheme()
  return (
    <div>
      <span data-testid="theme">{theme}</span>
      <span data-testid="resolved">{resolvedTheme}</span>
      <button onClick={() => setTheme("light")}>Set Light</button>
      <button onClick={() => setTheme("dark")}>Set Dark</button>
      <button onClick={() => setTheme("system")}>Set System</button>
      <input aria-label="Text input" />
      <textarea aria-label="Text area" />
      <select aria-label="Select box">
        <option value="a">A</option>
      </select>
      <div
        contentEditable
        suppressContentEditableWarning
        data-testid="editable"
      >
        Editable
      </div>
    </div>
  )
}

describe("ThemeProvider", () => {
  it("defaults to system theme and reacts to OS preference changes", () => {
    render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>
    )

    expect(screen.getByTestId("theme")).toHaveTextContent("system")
    expect(screen.getByTestId("resolved")).toHaveTextContent("light")
    expect(document.documentElement).toHaveClass("light")

    act(() => {
      setPrefersDark(true)
    })

    expect(screen.getByTestId("resolved")).toHaveTextContent("dark")
    expect(document.documentElement).toHaveClass("dark")
  })

  it("persists theme in localStorage and restores on remount", async () => {
    const user = userEvent.setup()
    const { unmount } = render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>
    )

    await user.click(screen.getByRole("button", { name: "Set Dark" }))
    expect(window.localStorage.getItem("theme")).toBe("dark")
    expect(document.documentElement).toHaveClass("dark")
    expect(document.head.querySelector("style")).toBeNull()

    unmount()
    document.documentElement.className = ""

    render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>
    )

    expect(screen.getByTestId("theme")).toHaveTextContent("dark")
    expect(document.documentElement).toHaveClass("dark")
  })

  it("syncs theme changes across tabs via storage event", () => {
    render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>
    )

    act(() => {
      window.dispatchEvent(
        new StorageEvent("storage", {
          key: "theme",
          newValue: "dark",
          storageArea: window.localStorage,
        })
      )
    })

    expect(screen.getByTestId("theme")).toHaveTextContent("dark")
    expect(document.documentElement).toHaveClass("dark")
  })

  it("keeps the global D shortcut disabled by default", () => {
    render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>
    )

    fireEvent.keyDown(document.body, { key: "d" })
    expect(screen.getByTestId("theme")).toHaveTextContent("system")
    expect(document.documentElement).toHaveClass("light")
  })

  it("toggles theme with D when enableKeyboardShortcut is true and ignores modifiers/editable targets", () => {
    render(
      <ThemeProvider enableKeyboardShortcut>
        <ThemeProbe />
      </ThemeProvider>
    )

    fireEvent.keyDown(document.body, { key: "d", ctrlKey: true })
    fireEvent.keyDown(document.body, { key: "d", metaKey: true })
    fireEvent.keyDown(document.body, { key: "d", altKey: true })
    fireEvent.keyDown(document.body, { key: "d", shiftKey: true })
    expect(screen.getByTestId("theme")).toHaveTextContent("system")

    fireEvent.keyDown(screen.getByLabelText("Text input"), { key: "d" })
    fireEvent.keyDown(screen.getByLabelText("Text area"), { key: "d" })
    fireEvent.keyDown(screen.getByLabelText("Select box"), { key: "d" })
    fireEvent.keyDown(screen.getByTestId("editable"), { key: "d" })
    expect(screen.getByTestId("theme")).toHaveTextContent("system")

    fireEvent.keyDown(document.body, { key: "d" })
    expect(screen.getByTestId("theme")).toHaveTextContent("dark")
    expect(document.documentElement).toHaveClass("dark")

    fireEvent.keyDown(document.body, { key: "D" })
    expect(screen.getByTestId("theme")).toHaveTextContent("light")
    expect(document.documentElement).toHaveClass("light")
  })
})
