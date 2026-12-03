import { defineConfig } from "vite";
import { createHash } from "node:crypto";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
export default defineConfig({
  server: { proxy: { "/api": "http://127.0.0.1:8262" } },
  plugins: [
    {
      name: "cinema-offline-shell",
      closeBundle() {
        const assets = readdirSync("dist/assets")
          .filter((x) => /\.(js|css)$/.test(x))
          .map((x) => "/assets/" + x);
        const path = "dist/sw.js";
        let source = readFileSync(path, "utf8");
        source = source.replace(
          '"__PRECACHE_ASSETS__"',
          assets.map((x) => JSON.stringify(x)).join(","),
        );
        source = source.replace(
          "cinema-shell-v1",
          "cinema-shell-" +
            createHash("sha256")
              .update(assets.join(","))
              .digest("hex")
              .slice(0, 12),
        );
        writeFileSync(path, source);
      },
    },
  ],
});
