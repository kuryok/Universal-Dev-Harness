;(function () {
  function preference(key) {
    try {
      return window.localStorage.getItem(key)
    } catch {
      return null
    }
  }

  const theme = preference("theme")
  const dark =
    theme === "dark" ||
    (theme !== "light" &&
      window.matchMedia("(prefers-color-scheme: dark)").matches)
  const accents = ["blue", "zinc", "green", "rose"]
  const savedAccent = preference("accent-theme")
  const accent = accents.includes(savedAccent) ? savedAccent : "blue"
  document.documentElement.classList.add(
    dark ? "dark" : "light",
    "theme-" + accent
  )
})()
