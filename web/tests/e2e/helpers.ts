/** Helpers for the end-to-end tests against the running docker compose stack (PLAN E7). Secrets stay in variables. */
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, type Page } from "@playwright/test";

export const REPO = resolve(import.meta.dirname, "../../..");
export const OUT = process.env.E2E_OUT ?? resolve(REPO, ".work/e2e-results/adhoc");
export const SHOT = `${OUT}/screenshots`;
/** The run's own unit, never the phone-demo unit (dev-test): provisioning re-registers a unit, which would end the phone's
 *  session and invalidate its QR code. scripts/e2e.sh creates the broker login and exports E2E_UNIT_PASSWORD. */
export const UNIT = process.env.E2E_UNIT ?? "e2e-unit";
export const CALLSIGN = process.env.E2E_UNIT_CALLSIGN ?? "N998AL";
export const USER = process.env.E2E_USER ?? "";
export const PASS = process.env.E2E_PASS ?? "";
/** The ATC operator login (G2): scripts/e2e.sh creates a throwaway operator and exports these. */
export const OPS_USER = process.env.E2E_OPS_USER ?? "";
export const OPS_PASS = process.env.E2E_OPS_PASS ?? "";
const PATH = `/usr/local/bin:/opt/homebrew/sbin:/opt/homebrew/bin:${process.env.PATH ?? ""}`;

/** One value from .env (never logged). */
export function envKey(name: string): string {
  const line = readFileSync(`${REPO}/.env`, "utf8").split("\n").find((l) => l.startsWith(name + "="));
  if (!line) throw new Error(`${name} missing from .env`);
  return line.slice(name.length + 1).trim().replace(/^['"]|['"]$/g, "");
}

/** Register the test unit through the devices CLI inside the backend container; returns the pairing code. */
export function provision(vehicleType: "passenger" | "medical" = "passenger"): string {
  const out = execFileSync("docker", ["compose", "exec", "-T", "-e", "AEROLINK_SITE=https://localhost", "backend", "python", "-m",
    "aerolink.service.devices", "add", UNIT, vehicleType, "--callsign", CALLSIGN, "--demo", "--out-dir", "/tmp/labels"], { cwd: REPO, env: { ...process.env, PATH }, encoding: "utf8" });
  const m = /pairing code \(shown once\): (\S+)/.exec(out);
  if (!m) throw new Error("provisioning printed no code");
  return m[1];
}

export interface FakeUnit {
  proc: ChildProcess;
  /** Wall-clock times (ms) of the unit's log lines, by text. */
  lines: { t: number; text: string }[];
  stop(): void;
  kill(): void;
  when(re: RegExp): number | undefined;
}

/** The firmware stand-in (scripts/fake_unit.py) over TLS 8883 with the test unit's own credentials. */
export function startUnit(args: string[] = [], vehicleType: "passenger" | "medical" = "passenger"): FakeUnit {
  const py = `${REPO}/backend/.venv/bin/python`;
  const proc = spawn(py, [`${REPO}/scripts/fake_unit.py`, "--id", UNIT, "--host", "localhost", "--tls", "--ca", `${REPO}/mosquitto/certs/ca.crt`,
    "--vehicle-type", vehicleType, ...(args.includes("--route") || args.includes("--track") ? [] : ["--route", "ev-lal,ev-sef"]), ...args],
  { cwd: `${REPO}/backend`, env: { ...process.env, MQTT_PASSWORD: process.env.E2E_UNIT_PASSWORD ?? envKey("MQTT_TEST_UNIT_PASSWORD"), PYTHONUNBUFFERED: "1" }, stdio: ["ignore", "pipe", "pipe"] });
  const lines: { t: number; text: string }[] = [];
  const feed = (b: Buffer) => b.toString().split("\n").filter(Boolean).forEach((text) => lines.push({ t: Date.now(), text }));
  proc.stdout?.on("data", feed);
  proc.stderr?.on("data", feed);
  return {
    proc, lines,
    stop: () => { proc.kill("SIGTERM"); },
    kill: () => { proc.kill("SIGKILL"); },
    when: (re) => lines.find((l) => re.test(l.text))?.t,
  };
}

export const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** An APIRequestContext signed in as the throwaway ATC operator (G2). */
export async function operatorApi() {
  const { request } = await import("@playwright/test");
  const ctx = await request.newContext({ baseURL: process.env.E2E_BASE ?? "https://localhost", ignoreHTTPSErrors: true });
  const r = await ctx.post("/api/auth/login", { data: { username: OPS_USER, password: OPS_PASS } });
  if (r.status() !== 200) throw new Error(`operator login failed: ${r.status()}`);
  return ctx;
}

/** Plan one flight for the test unit through the pilot API (what the phone does), so ATC views have a route to show. */
export async function planFlightFor(unitDest = "ev-orl"): Promise<{ unit: FakeUnit; code: string; end: () => Promise<void> }> {
  const { request } = await import("@playwright/test");
  const code = provision();
  const unit = startUnit();
  const ctx = await request.newContext({ baseURL: process.env.E2E_BASE ?? "https://localhost", ignoreHTTPSErrors: true });
  const paired = await ctx.post(`/api/devices/${UNIT}/pair`, { data: { code } });
  if (paired.status() !== 200) throw new Error(`pairing failed: ${paired.status()}`);
  for (let i = 0; i < 40; i++) { const d = await (await ctx.get(`/api/devices/${UNIT}`)).json(); if (d.online) break; await sleep(1000); }
  const rid = crypto.randomUUID();
  const resp = await (await ctx.post(`/api/devices/${UNIT}/route-request`, { data: { destination: unitDest, request_id: rid } })).json();
  const sel = await ctx.post(`/api/devices/${UNIT}/route-selection`, { data: { request_id: rid, route_id: resp.routes[0].route_id } });
  if (sel.status() !== 200) throw new Error(`route selection failed: ${sel.status()}`);
  // the pilot's End: leaves no flight behind for the next test (the unit must still be online for it)
  return { unit, code, end: async () => { await ctx.post(`/api/devices/${UNIT}/flight/end`); await ctx.dispose(); } };
}

/** The disclaimer text version the screens acknowledge (backend ai_api.DISCLAIMER_VERSION). */
export const DISCLAIMER_VERSION = "2026-11-27";

/** U5: no Unicode symbols in anything a screen shows (the guard-test regex), plus " > " and "=" . */
export const SYMBOLS = /[°±·×‐-―•…←-⇿─-➿⬀-⯿]| > |=/;

/** Fails when the page's visible text, any aria-label, title, placeholder or alt carries a symbol (U5). */
export async function expectPlainText(page: Page, where: string): Promise<void> {
  const found = await page.evaluate((src) => {
    const re = new RegExp(src);
    const texts: string[] = [document.body.innerText];
    document.querySelectorAll("[aria-label],[title],[placeholder],[alt]").forEach((e) => {
      for (const a of ["aria-label", "title", "placeholder", "alt"]) { const v = e.getAttribute(a); if (v) texts.push(v); }
    });
    const out: string[] = [];
    for (const t of texts) { const m = re.exec(t); if (m) out.push(`${JSON.stringify(m[0])} in ${JSON.stringify(t.slice(Math.max(0, m.index - 30), m.index + 30))}`); }
    return out;
  }, SYMBOLS.source);
  expect(found, `symbols in the visible text of ${where}`).toEqual([]);
}

/** One query on the stack's database (read, or the test unit's own rows); returns the unaligned tuples-only output. */
export function psql(sql: string): string {
  return execFileSync("docker", ["compose", "exec", "-T", "postgres", "psql", "-U", "aerolink", "-d", "aerolink", "-At", "-c", sql],
    { cwd: REPO, env: { ...process.env, PATH }, encoding: "utf8" }).trim();
}

/** The one-time AI notice shows until this unit's pilot taps "I understand": tap it when it is due so the test can use the screen. */
export async function dismissNotice(page: Page): Promise<void> {
  const dev = await (await page.request.get(`/api/devices/${UNIT}`)).json();
  if (dev.ai_ack_version === DISCLAIMER_VERSION) return;
  await page.locator("#ai-ok").click({ timeout: 20_000 });
  await expect(page.locator("#ai-notice")).toHaveCount(0);
}

/** Same for the operator's one-time notice on the Ops dashboard (acknowledged under the operator's name). */
export async function dismissOpsNotice(page: Page): Promise<void> {
  const me = await (await page.request.get("/api/auth/me")).json();
  if (me.ai_ack_version === DISCLAIMER_VERSION) return;
  await page.locator("#ai-ack-btn").click({ timeout: 20_000 });
  await expect(page.locator("#ai-ack")).toBeHidden();
}

/** The pilot's End: two taps (arm, confirm). Retried, because a banner redraw can disarm it between the taps. */
export async function endFlight(page: Page): Promise<void> {
  await expect(async () => {
    const end = page.locator("#end-btn");
    if ((await end.getAttribute("aria-label")) !== "Tap again to end the flight") await end.evaluate((b) => (b as HTMLButtonElement).click()); // a real tap; Playwright's own scroll-into-view stalls on this fixed bar
    await expect(end).toHaveAttribute("aria-label", "Tap again to end the flight", { timeout: 5000 });
    await end.evaluate((b) => (b as HTMLButtonElement).click());
    await expect(page.locator("#dest-search")).toBeEnabled({ timeout: 15_000 });
  }).toPass({ timeout: 90_000 });
}

/** After pairing: a flight left behind by an earlier test shows the navigation screen (no "Where to?"), so end it first. */
export async function toIdleScreen(page: Page): Promise<void> {
  await page.locator("#type-badge, #end-btn").first().waitFor({ state: "visible", timeout: 30_000 });
  if (await page.locator("#end-btn").isVisible()) await endFlight(page);
  await expect(page.locator("#type-badge")).toBeVisible({ timeout: 30_000 });
}
