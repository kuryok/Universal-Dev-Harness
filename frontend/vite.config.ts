import path from "path"
import { fileURLToPath } from "url"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const apiTarget = process.env.UDH_API_URL || "http://127.0.0.1:8787"
const parsedApiTarget = new URL(apiTarget)
if (
  parsedApiTarget.protocol !== "http:" ||
  parsedApiTarget.hostname !== "127.0.0.1"
) {
  throw new Error(
    "UDH_API_URL deve apontar exclusivamente para loopback http://127.0.0.1:<porta>."
  )
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    host: "127.0.0.1",
    proxy: {
      "/api": {
        target: parsedApiTarget.origin,
        changeOrigin: true,
        configure(proxy) {
          proxy.on("proxyReq", (proxyReq) => {
            proxyReq.setHeader("host", parsedApiTarget.host)
            if (proxyReq.getHeader("origin")) {
              proxyReq.setHeader("origin", parsedApiTarget.origin)
            }
            if (proxyReq.getHeader("sec-fetch-site")) {
              proxyReq.setHeader("sec-fetch-site", "same-origin")
            }
          })
        },
      },
    },
  },
})
