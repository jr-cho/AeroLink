import { resolve } from "node:path";
import type { Page } from "@playwright/test";
import { MockBackend, type BackendOptions } from "./mock/backend.ts";

export const SHOTS = resolve(import.meta.dirname, "../../.work/e2e-results/EPIC-06");

export async function setup(page: Page, opts: BackendOptions = {}): Promise<MockBackend> {
  const b = new MockBackend(opts);
  await b.install(page);
  return b;
}

/** A throwaway value for password fields: the mocks accept anything except their two sentinels. */
export const throwaway = () => `t-${crypto.randomUUID()}`;

/** One shared wait for the map to finish loading (real basemap + software GL is slow on a loaded machine). */
export const MAP_READY_TIMEOUT = 20_000;
