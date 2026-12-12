const TOKEN_PATTERN = /^[A-Za-z0-9_-]{16,128}$/

export function readSessionToken(): string | null {
  const fragment = new URLSearchParams(window.location.hash.slice(1))
  if (!fragment.has("token")) return null

  const tokens = fragment.getAll("token")
  window.history.replaceState(
    window.history.state,
    "",
    window.location.pathname + window.location.search
  )
  return tokens.length === 1 && TOKEN_PATTERN.test(tokens[0]) ? tokens[0] : null
}
