/**
 * Real-stack check for the Pilot view (not part of `npm run test:e2e`): drives a real browser against `npm run dev`
 * (Vite proxying to a backend on the host started with a TEMP env file, see .work/tests/EPIC-07-TESTS.md).
 * Needs env: JUDGE_PW (the throwaway Judge password; never printed, never typed into a visible form), OUT (screenshot
 * folder). Optional: BASE, DEST_NAME, AIRCRAFT, FLY=0 (skip the flight), PHONE=1.
 */
import { chromium } from "@playwright/test";

const BASE = process.env.BASE ?? "http://localhost:5183";
const OUT = process.env.OUT;
const PW = process.env.JUDGE_PW;
const DEST_NAME = process.env.DEST_NAME ?? "Water Street (Downtown Tampa)";
const AIRCRAFT = process.env.AIRCRAFT ?? "demo-01";
if (!OUT || !PW) throw new Error("set OUT and JUDGE_PW");
const log = (...a) => console.log(...a);

const browser = await chromium.launch({ args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] });
try {
  // 1. Ops: log in through the API (no password field is ever on screen), acknowledge, read the aircraft's QR URL.
  const ops = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const login = await ops.request.post(`${BASE}/api/auth/login`, { data: { username: "Judge", password: PW } });
  log("ops login status", login.status());
  const disc = await (await ops.request.get(`${BASE}/api/disclaimer`)).json();
  await ops.request.post(`${BASE}/api/auth/ack`, { data: { version: disc.version } });
  const opsPage = await ops.newPage();
  await opsPage.goto(`${BASE}/ops/aircraft`);
  const card = opsPage.locator(`[data-testid=aircraft-card][data-aircraft-id=${AIRCRAFT}]`);
  await card.waitFor();
  const pairingUrl = await card.getAttribute("data-pairing-url");
  log("pairing url host/path:", new URL(pairingUrl).origin + new URL(pairingUrl).pathname, "(code hidden)");
  await opsPage.screenshot({ path: `${OUT}/real-ops-aircraft.png` });

  if (process.env.MODE === "pairing") {
    // Pairing-only checks on the real backend: bad code, manual entry (lower case, dashes), connection, Leave aircraft.
    const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const p = await ctx.newPage();
    const code = new URL(pairingUrl).searchParams.get("code");
    await p.goto(`${BASE}/device/${AIRCRAFT}?code=WRONGCODE9`);
    log("bad code message:", await p.getByTestId("pair-error").innerText(), "| url:", new URL(p.url()).pathname + new URL(p.url()).search);
    await p.goto(`${BASE}/pilot/pair`);
    await p.getByLabel("Aircraft ID").fill(AIRCRAFT);
    await p.getByLabel("Pairing code").fill(`${code.slice(0, 5)}-${code.slice(5)}`.toLowerCase());
    await p.getByRole("button", { name: "Pair", exact: true }).click();
    await p.getByRole("button", { name: "Settings" }).waitFor();
    await p.getByRole("button", { name: "I understand" }).click();
    await p.getByRole("button", { name: "Settings" }).click(); // callsign and connection live in the Settings sheet
    await p.getByTestId("pilot-callsign").waitFor();
    log("manual entry paired as", await p.getByTestId("pilot-callsign").innerText());
    await p.getByTestId("connection").and(p.locator("[data-state=live]")).waitFor({ timeout: 15_000 });
    log("pilot socket state: live");
    await p.reload();
    await p.getByRole("button", { name: "Settings" }).click();
    await p.getByTestId("pilot-callsign").waitFor();
    log("after reload: disclaimer modal count", await p.getByTestId("disclaimer-modal").count());
    await p.getByRole("button", { name: "Leave aircraft" }).click();
    await p.waitForURL(`${BASE}/`);
    log("left the aircraft, now at", new URL(p.url()).pathname);
    await p.goto(`${BASE}/pilot`);
    await p.waitForURL(`${BASE}/`);
    log("/pilot after leaving goes to", new URL(p.url()).pathname);
    await ctx.close();
    await ops.close();
    process.exit(0);
  }

  // 2. Restart the scenario so every demo aircraft is at its home pad, and wait for the scripted run to be ready.
  const put = await ops.request.put(`${BASE}/api/scenario`, { data: { name: "demo_congestion" } });
  log("restart scenario status", put.status(), JSON.stringify(await put.json()));
  await new Promise((r) => setTimeout(r, 10_000));

  // 3. Pilot: pair through the QR link on a fresh browser context.
  const viewport = process.env.PHONE ? { width: 375, height: 740 } : { width: 1440, height: 900 };
  const pilot = await browser.newContext({ viewport });
  const page = await pilot.newPage();
  page.on("response", async (r) => {
    const u = new URL(r.url());
    if (["/api/pair", "/api/routes", "/api/flights"].includes(u.pathname) && r.request().method() === "POST") log("response", r.request().method(), u.pathname, r.status());
  });
  const u = new URL(pairingUrl);
  await page.goto(`${BASE}${u.pathname}${u.search}`);
  await page.getByRole("button", { name: "Settings" }).waitFor();
  log("paired, url now", new URL(page.url()).pathname + new URL(page.url()).search);
  await page.getByTestId("disclaimer-modal").waitFor();
  await page.screenshot({ path: `${OUT}/real-disclaimer.png` });
  await page.getByRole("button", { name: "I understand" }).click();
  await page.getByTestId("map").waitFor();
  log("origin shown:", await page.getByTestId("origin").innerText());
  await page.getByRole("button", { name: "Settings" }).click();
  log("paired as", await page.getByTestId("pilot-callsign").innerText());
  await page.keyboard.press("Escape");

  // 4. Request the route.
  await page.getByRole("button", { name: "Destinations", exact: true }).click();
  await page.getByTestId("destinations").getByRole("button", { name: DEST_NAME }).click(); // asks for routes straight away
  await Promise.race([page.getByTestId("options").waitFor(), page.getByTestId("plan-error").waitFor()]);
  if (await page.getByTestId("plan-error").count()) {
    log("PLAN ERROR:", await page.getByTestId("plan-error").innerText());
    await page.screenshot({ path: `${OUT}/real-plan-error.png` });
  } else {
    await page.waitForTimeout(1500);
    log("options:\n" + (await page.getByTestId("options").innerText()).replace(/\n+/g, " | "));
    log("recommended badge on:", await page.locator("[data-testid=option-recommended]").count(), "shortest option:", await page.locator("[data-testid=option-shortest]").count(), "agree banner:", await page.getByTestId("agree").count());
    await page.getByRole("button", { name: "Why this route" }).click();
    log("compare:\n" + (await page.getByTestId("compare").innerText()).replace(/\n+/g, " | "));
    await page.getByRole("button", { name: "Back to the route options" }).click();
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.screenshot({ path: `${OUT}/real-1-options${process.env.PHONE ? "-phone" : ""}.png` });

    // 5. Fly it and wait for the result card.
    if (process.env.FLY !== "0") {
      await page.getByRole("button", { name: "Go", exact: true }).click();
      await Promise.race([page.getByTestId("flight-panel").waitFor(), page.getByTestId("plan-error").waitFor()]);
      if (await page.getByTestId("plan-error").count()) log("START ERROR:", await page.getByTestId("plan-error").innerText());
      else {
        log("flying:", (await page.getByTestId("flight-panel").innerText()).replace(/\n+/g, " | ").slice(0, 300));
        await page.screenshot({ path: `${OUT}/real-flight${process.env.PHONE ? "-phone" : ""}.png` });
        await page.getByTestId("result-card").waitFor({ timeout: 420_000 });
        log("result:\n" + (await page.getByTestId("result-card").innerText()).replace(/\n+/g, " | "));
        await page.screenshot({ path: `${OUT}/real-2-result${process.env.PHONE ? "-phone" : ""}.png` });
      }
    }
  }
  await pilot.close();
  await ops.close();
} finally {
  await browser.close();
}
