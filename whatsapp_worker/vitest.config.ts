import { defineConfig } from "vitest/config";
import { cloudflareTest } from "@cloudflare/vitest-plugin";

export default defineConfig({
  plugins: [
    cloudflareTest({
      wrangler: { configPath: "./wrangler.jsonc" },
      miniflare: {
        bindings: {
          WHATSAPP_TOKEN: "test-whatsapp-token",
          APP_SECRET: "test-app-secret",
          VERIFY_TOKEN: "test-verify-token",
        },
      },
    }),
  ],
});
