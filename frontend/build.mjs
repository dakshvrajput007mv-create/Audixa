import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const distDir = path.join(__dirname, "dist");
const assetsSrc = path.join(__dirname, "assets");
const assetsDest = path.join(distDir, "assets");

const rawApiUrl = (
  process.env.API_BASE_URL ||
  process.env.VITE_API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_BASE_URL ||
  ""
).trim().replace(/\/+$/, "");

if (process.env.VERCEL === "1" && !rawApiUrl) {
  console.warn(
    "[audixa-build] WARNING: API_BASE_URL is empty. Set API_BASE_URL in Vercel Environment Variables to your Render HTTPS URL."
  );
}

fs.rmSync(distDir, { recursive: true, force: true });
fs.mkdirSync(distDir, { recursive: true });

fs.copyFileSync(path.join(__dirname, "index.html"), path.join(distDir, "index.html"));
fs.copyFileSync(path.join(__dirname, "editor.html"), path.join(distDir, "editor.html"));
fs.cpSync(assetsSrc, assetsDest, { recursive: true });

const configPayload = `window.__AUDIXA_CONFIG__ = ${JSON.stringify({ API_BASE_URL: rawApiUrl })};\n`;
fs.writeFileSync(path.join(assetsDest, "js", "config.js"), configPayload, "utf-8");

console.log(`[audixa-build] Built frontend/dist with API_BASE_URL=${rawApiUrl || '"" (same-origin)'}`);
