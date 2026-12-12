import { StrictMode } from "react"
import { createRoot } from "react-dom/client"

import "./index.css"
import App from "./App"
import { readSessionToken } from "@/api/session"
import { AccentThemeProvider } from "@/components/accent-theme-provider"
import { ThemeProvider } from "@/components/theme-provider"

const token = readSessionToken()

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ThemeProvider>
      <AccentThemeProvider>
        <App token={token} />
      </AccentThemeProvider>
    </ThemeProvider>
  </StrictMode>
)
