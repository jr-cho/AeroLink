import { expect, type Page } from "@playwright/test";
import { MAP_READY_TIMEOUT } from "./helpers.ts";
import { AIRCRAFT_ID, GOOD_CODE, setupPilot, type PilotMock, type PilotOptions } from "./pilot-mock.ts";
import { DISCLAIMER_VERSION } from "./mock/shapes.ts";

/** A paired, acknowledged screen on `/pilot` with the request panel showing. */
export async function openPilot(page: Page, opts: PilotOptions = {}): Promise<PilotMock> {
  const m = await setupPilot(page, { paired: true, ackVersion: DISCLAIMER_VERSION, ...opts });
  await page.goto("/pilot");
  await expect(page.getByTestId("pilot-callsign")).toBeVisible();
  return m;
}

export async function pickDestination(page: Page, name: string): Promise<void> {
  await page.getByRole("radio", { name }).check();
}

/** Request routes to Orlando Executive and wait for the options. */
export async function requestOrlando(page: Page): Promise<void> {
  await pickDestination(page, "Orlando Executive Airport");
  await page.getByRole("button", { name: "Find routes" }).click();
  await expect(page.getByTestId("options")).toBeVisible();
}

export async function mapReady(page: Page): Promise<void> {
  await expect(page.getByTestId("map")).toHaveAttribute("data-ready", "1", { timeout: MAP_READY_TIMEOUT });
}

export const pairUrl = (code = GOOD_CODE, id = AIRCRAFT_ID) => `/device/${id}?code=${code}`;

/** The routes drawn on the map, read from the maplibre source. */
export async function drawnRoutes(page: Page): Promise<{ id: string; color: string; width: number }[]> {
  const data = await page.evaluate(async () => {
    const src = (window as any).__map?.getSource("routes");
    return src ? await src.getData() : null;
  });
  return (data?.features ?? []).map((f: any) => ({ id: f.properties.id, color: f.properties.color, width: f.properties.width }));
}

export function noHorizontalScroll(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
}

/** The map has loaded, has drawn `routes` (when expected) and has finished rendering: safe to screenshot. */
export async function mapSettled(page: Page, expectRoutes: boolean): Promise<void> {
  await mapReady(page);
  if (expectRoutes) await expect.poll(async () => (await drawnRoutes(page)).length, { timeout: MAP_READY_TIMEOUT }).toBeGreaterThan(0);
  await page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        const m = (window as any).__map;
        m.resize();
        m.once("idle", () => resolve());
        m.triggerRepaint();
      }),
  );
}
