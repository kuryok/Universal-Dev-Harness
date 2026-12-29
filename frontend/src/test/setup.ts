import "@testing-library/jest-dom/vitest"
import { cleanup } from "@testing-library/react"
import { afterEach, beforeEach, vi } from "vitest"

let prefersDark = false
const mediaListeners = new Set<(event: MediaQueryListEvent) => void>()

export function setPrefersDark(value: boolean) {
  prefersDark = value
  const event = {
    matches: prefersDark,
    media: "(prefers-color-scheme: dark)",
  } as MediaQueryListEvent
  for (const listener of mediaListeners) {
    listener(event)
  }
}

function createMemoryStorage(): Storage {
  const store = new Map<string, string>()
  return {
    get length() {
      return store.size
    },
    clear() {
      store.clear()
    },
    getItem(key: string) {
      return store.get(String(key)) ?? null
    },
    key(index: number) {
      return Array.from(store.keys())[index] ?? null
    },
    removeItem(key: string) {
      store.delete(String(key))
    },
    setItem(key: string, value: string) {
      store.set(String(key), String(value))
    },
  }
}

beforeEach(() => {
  prefersDark = false
  mediaListeners.clear()
  if (typeof window === "undefined") return
  if (typeof window.localStorage?.clear !== "function") {
    Object.defineProperty(window, "localStorage", {
      writable: true,
      configurable: true,
      value: createMemoryStorage(),
    })
  }
  if (typeof window.sessionStorage?.clear !== "function") {
    Object.defineProperty(window, "sessionStorage", {
      writable: true,
      configurable: true,
      value: createMemoryStorage(),
    })
  }
  window.localStorage.clear()
  window.sessionStorage.clear()
  document.documentElement.className = ""
  document.documentElement.style.colorScheme = ""

  Object.defineProperty(window, "matchMedia", {
    writable: true,
    configurable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      get matches() {
        return query === "(prefers-color-scheme: dark)" ? prefersDark : false
      },
      media: query,
      onchange: null,
      addListener: vi.fn((cb: (event: MediaQueryListEvent) => void) => {
        mediaListeners.add(cb)
      }),
      removeListener: vi.fn((cb: (event: MediaQueryListEvent) => void) => {
        mediaListeners.delete(cb)
      }),
      addEventListener: vi.fn(
        (type: string, cb: (event: MediaQueryListEvent) => void) => {
          if (type === "change") {
            mediaListeners.add(cb)
          }
        }
      ),
      removeEventListener: vi.fn(
        (type: string, cb: (event: MediaQueryListEvent) => void) => {
          if (type === "change") {
            mediaListeners.delete(cb)
          }
        }
      ),
      dispatchEvent: vi.fn(),
    })),
  })

  if (typeof globalThis.ResizeObserver === "undefined") {
    globalThis.ResizeObserver = class ResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
  }

  if (!HTMLElement.prototype.hasPointerCapture) {
    HTMLElement.prototype.hasPointerCapture = () => false
  }
  if (!HTMLElement.prototype.setPointerCapture) {
    HTMLElement.prototype.setPointerCapture = () => {}
  }
  if (!HTMLElement.prototype.releasePointerCapture) {
    HTMLElement.prototype.releasePointerCapture = () => {}
  }
  if (!Element.prototype.scrollIntoView) {
    Element.prototype.scrollIntoView = () => {}
  }
})

afterEach(() => {
  if (typeof document !== "undefined") {
    cleanup()
  }
})
