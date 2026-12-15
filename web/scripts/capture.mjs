// README screenshots and the live-map demo GIF, taken from a running dashboard.
//
// Why a script: the screenshots go stale with every UI change, and hand-made ones never match
// each other in size or timing. This takes all of them the same way, from any deployment.
//
// Usage (from web/):  node scripts/capture.mjs [baseUrl] [outDir] [only]
//   baseUrl  default http://localhost:3000 (or the Terraform `url` output)
//   outDir   default ../docs/media
//   only     optional name prefix, e.g. "live-map" or "demo"
// Needs `make live` running (buses moving), `npx playwright install chromium`, and ffmpeg
// for the GIF. `make screenshots` does all of that.

import { execFileSync } from "node:child_process";
import { mkdirSync, readdirSync, renameSync, rmSync } from "node:fs";
import path from "node:path";
import { chromium, devices } from "playwright";

const BASE = (process.argv[2] ?? "http://localhost:3000").replace(/\/$/, "");
const OUT = path.resolve(process.argv[3] ?? "../docs/media");
const ONLY = process.argv[4] ?? "";

// WebGL in headless Chromium: SwiftShader renders deck.gl and MapLibre without a GPU.
const LAUNCH = { args: ["--use-gl=angle", "--use-angle=swiftshader", "--ignore-gpu-blocklist"] };
const DESKTOP = { viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2, colorScheme: "dark" };

// [file name, path, ms to wait for data, tiles and animations to settle]
const PAGES = [
  ["live-map", "/", 15000],
  ["route-health", "/routes", 12000],
  ["corridors", "/corridors", 12000],
  ["network", "/network", 12000],
  ["alerts", "/alerts", 8000],
  ["pipeline", "/pipeline", 8000],
  ["about", "/about", 5000],
];

const wanted = (name) => !ONLY || name.startsWith(ONLY);
const problems = [];

async function shoot(browser, contextOptions, name, urlPath, waitMs, action) {
  if (!wanted(name)) return;
  const context = await browser.newContext(contextOptions);
  const page = await context.newPage();
  page.on("pageerror", (err) => problems.push(`${name}: ${err.message}`));
  await page.goto(BASE + urlPath, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(waitMs);
  if (action) await action(page);
  await page.screenshot({ path: path.join(OUT, `${name}.png`) });
  console.log(`saved ${name}.png`);
  await context.close();
}

async function searchRoute(page, query) {
  await page.fill('input[aria-label="Search routes"]', query);
  await page.waitForTimeout(1500);
  await page.keyboard.press("Enter");
  await page.waitForTimeout(6000);
}

// Record the live map for a while, then turn the WebM into a small looping GIF.
async function recordDemo(browser) {
  if (!wanted("demo")) return;
  const videoDir = path.join(OUT, ".video");
  rmSync(videoDir, { recursive: true, force: true });
  const context = await browser.newContext({
    viewport: { width: 1280, height: 760 },
    colorScheme: "dark",
    recordVideo: { dir: videoDir, size: { width: 1280, height: 760 } },
  });
  const page = await context.newPage();
  await page.goto(`${BASE}/`, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(14000); // tiles, first WebSocket snapshot
  await page.waitForTimeout(10000); // buses gliding
  await searchRoute(page, "500d"); // fly to one route and highlight it
  await page.waitForTimeout(6000);
  await context.close(); // flushes the video

  const webm = readdirSync(videoDir).find((f) => f.endsWith(".webm"));
  if (!webm) throw new Error("no video recorded");
  const src = path.join(videoDir, webm);
  renameSync(src, path.join(OUT, "demo.webm"));
  rmSync(videoDir, { recursive: true, force: true });

  // Skip the loading seconds; 10 fps, 800 px wide and 96 colours keep the GIF under ~8 MB
  // (GitHub renders larger ones slowly in a README).
  const filters = "fps=10,scale=800:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle";
  execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-ss", "12", "-i", path.join(OUT, "demo.webm"), "-t", "18", "-vf", filters, path.join(OUT, "demo.gif")]);
  rmSync(path.join(OUT, "demo.webm"));
  console.log("saved demo.gif");
}

mkdirSync(OUT, { recursive: true });
const browser = await chromium.launch(LAUNCH);
try {
  for (const [name, urlPath, waitMs] of PAGES) await shoot(browser, DESKTOP, name, urlPath, waitMs);
  await shoot(browser, DESKTOP, "ward-coverage", "/network", 12000, async (page) => {
    await page.getByText("Coverage by ward", { exact: true }).evaluate((el) => el.scrollIntoView({ block: "start" }));
    await page.waitForTimeout(4000);
  });
  await shoot(browser, DESKTOP, "metro-access", "/network", 12000, async (page) => {
    await page.getByText("Metro first and last mile", { exact: true }).evaluate((el) => el.scrollIntoView({ block: "start" }));
    await page.waitForTimeout(4000);
  });
  await shoot(browser, DESKTOP, "live-map-metro", "/", 12000, async (page) => {
    await page.click('button[aria-pressed]:has-text("Metro")');
    await page.waitForTimeout(5000);
  });
  await shoot(browser, DESKTOP, "live-map-route", "/", 12000, (page) => searchRoute(page, "500d"));
  await shoot(browser, DESKTOP, "live-map-light", "/", 12000, async (page) => {
    await page.click('button[aria-label="Switch to light mode"]');
    await page.waitForTimeout(4000);
  });
  await shoot(browser, { ...devices["iPhone 14"], colorScheme: "dark" }, "phone-live-map", "/", 15000);
  await recordDemo(browser);
} finally {
  await browser.close();
}
if (problems.length) console.warn(`page errors:\n${problems.join("\n")}`);
