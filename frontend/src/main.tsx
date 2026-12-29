import { StrictMode } from "react"
import { createRoot } from "react-dom/client"

import "./index.css"
import App from "./App"
import { readSessionToken } from "@/api/session"
import { AccentThemeProvider } from "@/components/accent-theme-provider"
import { ThemeProvider } from "@/components/theme-provider"

const token = readSessionToken()

createRoot(document.getElementById("root")!, {
  onCaughtError() {
    // O boundary registra sua mensagem redigida sem o erro bruto do React.
  },
  onUncaughtError() {
    console.error("Erro inesperado na interface do UDH.")
  },
  onRecoverableError() {
    console.error("A interface do UDH se recuperou de um erro.")
  },
}).render(
  <StrictMode>
    <ThemeProvider>
      <AccentThemeProvider>
        <App token={token} />
      </AccentThemeProvider>
    </ThemeProvider>
  </StrictMode>
)
