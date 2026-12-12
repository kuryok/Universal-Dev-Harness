import { afterEach, expect, it } from "vitest"

import { readSessionToken } from "./session"

const fixture = "a".repeat(64)

afterEach(() => {
  history.replaceState(null, "", "/")
})

it("consumes the launch fragment without putting the session in storage", () => {
  history.replaceState(null, "", "/?source=launch#token=" + fixture)
  expect(readSessionToken()).toBe(fixture)
  expect(location.hash).toBe("")
  expect(location.search).toBe("?source=launch")
  expect(readSessionToken()).toBeNull()
  expect(localStorage.length).toBe(0)
  expect(sessionStorage.length).toBe(0)
  expect(document.cookie).toBe("")
})

it.each(["invalid", fixture + "&token=" + fixture])(
  "rejects and clears an invalid or ambiguous launch fragment",
  (fragment) => {
    history.replaceState(null, "", "/#token=" + fragment)
    expect(readSessionToken()).toBeNull()
    expect(location.hash).toBe("")
  }
)

it("accepts the current Core launch token format", () => {
  const generatedFormat = "Az_9-".repeat(8) + "abc"
  history.replaceState(null, "", "/#token=" + generatedFormat)
  expect(readSessionToken()).toBe(generatedFormat)
  expect(location.hash).toBe("")
})
