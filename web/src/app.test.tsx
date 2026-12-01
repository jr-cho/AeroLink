import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BANNER, DISCLAIMER } from "../tests/mock/shapes.ts";
import { OpsSessionProvider } from "./auth/OpsSession.tsx";
import { BANNER_FALLBACK } from "./disclaimer/fallback.ts";
import { DisclaimerModal } from "./disclaimer/DisclaimerModal.tsx";
import { DisclaimerProvider } from "./disclaimer/DisclaimerProvider.tsx";
import { initialLive, liveReducer } from "./live/LiveProvider.tsx";
import { corridorLevels, edgeKey } from "./map/network.ts";
import { Login } from "./login/Login.tsx";
import { matchRoute, safeNext } from "./router.tsx";
import { fmtDuration, fmtKt } from "./shared/format.ts";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("disclaimer", () => {
  it("the built-in fallback banner equals the API's banner (W2)", () => {
    expect(BANNER_FALLBACK).toBe(BANNER);
    expect(DISCLAIMER.banner).toBe("Prototype · advisory only · not certified · not for flight · not ATC");
  });

  it("the modal shows the Ops text from the API and acknowledges its version", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json(200, DISCLAIMER)));
    const onAck = vi.fn(async () => ({ ok: true }));
    render(
      <DisclaimerProvider>
        <DisclaimerModal side="ops" onAcknowledge={onAck} />
      </DisclaimerProvider>,
    );
    expect(await screen.findByTestId("disclaimer-text")).toHaveProperty("textContent", DISCLAIMER.ops);
    await userEvent.click(screen.getByRole("button", { name: "I understand" }));
    expect(onAck).toHaveBeenCalledWith(DISCLAIMER.version);
  });

  it("the modal cannot be acknowledged without the API text", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json(500, { detail: "down" })));
    render(
      <DisclaimerProvider>
        <DisclaimerModal side="ops" onAcknowledge={async () => ({ ok: true })} />
      </DisclaimerProvider>,
    );
    await screen.findByText(/could not be loaded/);
    expect((screen.getByRole("button", { name: "I understand" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("login form", () => {
  function setup(loginStatus: number) {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url.endsWith("/api/auth/me")) return json(401, { detail: "no session" });
        if (url.endsWith("/api/auth/login")) return json(loginStatus, loginStatus === 200 ? { username: "Judge", name: "Judge", expires_at: "2026-11-25T00:00:00Z", disclaimer_ack_version: null } : { detail: "x" });
        return json(200, DISCLAIMER);
      }),
    );
    render(
      <DisclaimerProvider>
        <OpsSessionProvider>
          <Login />
        </OpsSessionProvider>
      </DisclaimerProvider>,
    );
  }
  it("shows the 401 message", async () => {
    setup(401);
    await userEvent.type(screen.getByLabelText("Username"), "Judge");
    await userEvent.type(screen.getByLabelText("Password"), "not-a-real-password{Enter}");
    expect(await screen.findByText("Wrong username or password")).toBeTruthy();
  });
  it("shows the 429 message", async () => {
    setup(429);
    await userEvent.type(screen.getByLabelText("Username"), "Judge");
    await userEvent.type(screen.getByLabelText("Password"), "not-a-real-password{Enter}");
    expect(await screen.findByText("Too many attempts, wait a minute")).toBeTruthy();
  });
  it("does not pre-fill any credential", () => {
    setup(401);
    expect((screen.getByLabelText("Username") as HTMLInputElement).value).toBe("");
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("");
    expect(screen.getByLabelText("Username").getAttribute("placeholder")).toBeNull();
  });
});

describe("routing and helpers", () => {
  it("matches every route", () => {
    expect(matchRoute("/").name).toBe("landing");
    expect(matchRoute("/login").name).toBe("login");
    expect(matchRoute("/ops/").name).toBe("ops");
    expect(matchRoute("/ops/aircraft").name).toBe("ops-aircraft");
    expect(matchRoute("/pilot").name).toBe("pilot");
    expect(matchRoute("/pilot/pair").name).toBe("pilot-pair");
    expect(matchRoute("/device/demo-01")).toEqual({ name: "device", id: "demo-01" });
    expect(matchRoute("/nope").name).toBe("not-found");
  });
  it("only follows same-origin next paths", () => {
    expect(safeNext("/ops/aircraft")).toBe("/ops/aircraft");
    expect(safeNext("//evil.example")).toBe("/ops");
    expect(safeNext("https://evil.example")).toBe("/ops");
    expect(safeNext(null)).toBe("/ops");
  });
  it("takes the worst traffic level of both directions at the chosen horizon", () => {
    const edges = [
      { edge: "wp-a->wp-b", now: "low", in_15_min: "moderate", in_30_min: "low" },
      { edge: "wp-b->wp-a", now: "moderate", in_15_min: "low", in_30_min: "low" },
    ] as const;
    const now = corridorLevels([...edges], "now");
    expect(now.get(edgeKey("wp-b", "wp-a"))).toBe("moderate");
    expect(corridorLevels([...edges], "in_15_min").get(edgeKey("wp-a", "wp-b"))).toBe("moderate");
    expect(corridorLevels([...edges], "in_30_min").get(edgeKey("wp-a", "wp-b"))).toBe("low");
  });
  it("the live reducer keeps the latest snapshot", () => {
    const s = liveReducer(initialLive, { type: "snapshot", snapshot: { aircraft: [] } as never });
    expect(s.count).toBe(1);
    expect(liveReducer(s, { type: "reset" }).snapshot).toBeNull();
  });
  it("formats in aviation units", () => {
    expect(fmtKt(50)).toBe("97 kt");
    expect(fmtDuration(125)).toBe("2 min");
  });
});
