import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"

vi.mock("react-dom/client", () => ({ createRoot: vi.fn() }))

it("não envia erros brutos do renderizador React ao console", async () => {
  const root = document.createElement("div")
  root.id = "root"
  document.body.append(root)
  const render = vi.fn()
  vi.mocked(createRoot).mockReturnValue({ render, unmount: vi.fn() })
  const consoleError = vi.spyOn(console, "error").mockImplementation(() => {})

  try {
    await import("./main")
    expect(render).toHaveBeenCalledOnce()
    const [, options] = vi.mocked(createRoot).mock.calls[0]
    const sample = "conteúdo sintético privado"
    const error = new Error(sample)
    const info = { componentStack: sample }

    expect(options?.onCaughtError).toEqual(expect.any(Function))
    expect(options?.onUncaughtError).toEqual(expect.any(Function))
    expect(options?.onRecoverableError).toEqual(expect.any(Function))
    options?.onCaughtError?.(error, info)
    options?.onUncaughtError?.(error, info)
    options?.onRecoverableError?.(error, info)
    expect(consoleError.mock.calls).toHaveLength(2)
    for (const args of consoleError.mock.calls) {
      expect(args).toEqual([expect.any(String)])
      expect(args[0]).not.toContain(sample)
    }
  } finally {
    consoleError.mockRestore()
    root.remove()
  }
})
