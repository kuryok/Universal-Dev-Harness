import path from "path"
import { fileURLToPath } from "url"
import { mergeConfig, defineConfig } from "vitest/config"

import viteConfig from "./vite.config.ts"

const __dirname = path.dirname(fileURLToPath(import.meta.url))

export default mergeConfig(
  viteConfig,
  defineConfig({
    test: {
      environment: "jsdom",
      setupFiles: "./src/test/setup.ts",
      css: false,
      execArgv: ["--no-experimental-webstorage"],
    },
    resolve: {
      alias: {
        "@": path.resolve(__dirname, "./src"),
      },
    },
  })
)
