import { expect, test } from "@playwright/test";
import { DISCLAIMER_VERSION } from "./mock/shapes.ts";
import { drawnRoutes, expandTrip, mapReady, openPilot, openSettings, openWhy, pairUrl, pickDestination, requestOrlando } from "./pilot-helpers.ts";
import { agreeingOption, AIRCRAFT_ID, CALLSIGN, EXPLANATION, flightOf, GOOD_CODE, LIMITED_CODE, OPT_AI, OPT_SHORT, setupPilot, twoOptions, type ResultCase } from "./pilot-mock.ts";

// ---------------------------------------------------------------------------------------------- pairing

test("deep link pairs, strips the code from the URL and shows the paired header", async ({ page }) => {
  const m = await setupPilot(page, { paired: false });
  m.pairDelay = 600;
  await page.goto(pairUrl());
  await expect(page.getByText(`Connecting to ${AIRCRAFT_ID}`)).toBeVisible();
  await expect(page.getByRole("button", { name: "Settings" })).toBeVisible();
  await page.getByRole("button", { name: "I understand" }).click(); // pairing asks for the disclaimer again
  await openSettings(page);
  await expect(page.getByTestId("pilot-callsign")).toHaveText(CALLSIGN);
  await expect(page.getByTestId("pilot-aircraft-id")).toHaveText(AIRCRAFT_ID);
  await expect(page).toHaveURL(/\/pilot$/);
  expect(page.url()).not.toContain("code");
  expect(m.pairPosts).toEqual([{ aircraft_id: AIRCRAFT_ID, code: GOOD_CODE }]);
  await expect(page.getByTestId("connection")).toHaveAttribute("data-state", "live");
});

test("a wrong or rotated code shows the clear error, and the code is already out of the URL", async ({ page }) => {
  await setupPilot(page);
  await page.goto(pairUrl("WRONGCODE9"));
  await expect(page.getByTestId("pair-error")).toHaveText("This code is no longer valid: ask Ops for the current QR.");
  expect(page.url()).not.toContain("code");
  await expect(page.getByRole("link", { name: "Enter a code by hand" })).toBeVisible();
});

test("429 shows the wait message", async ({ page }) => {
  await setupPilot(page);
  await page.goto(pairUrl(LIMITED_CODE));
  await expect(page.getByTestId("pair-error")).toContainText("Wait a minute");
});

test("a link without a code explains itself", async ({ page }) => {
  await setupPilot(page);
  await page.goto(`/device/${AIRCRAFT_ID}`);
  await expect(page.getByTestId("pair-error")).toContainText("no pairing code");
});

test("manual entry accepts a lower-case code with dashes; Leave aircraft goes to the landing page", async ({ page }) => {
  const m = await setupPilot(page, { ackVersion: DISCLAIMER_VERSION });
  await page.goto("/pilot/pair");
  await page.getByLabel("Aircraft ID").fill(AIRCRAFT_ID);
  await page.getByLabel("Pairing code").fill("good-code-01");
  await page.getByRole("button", { name: "Pair", exact: true }).click();
  await expect(page.getByRole("button", { name: "Settings" })).toBeVisible();
  expect(m.pairPosts).toEqual([{ aircraft_id: AIRCRAFT_ID, code: GOOD_CODE }]);
  m.ackVersion = DISCLAIMER_VERSION;
  await page.getByRole("button", { name: "I understand" }).click();
  await openSettings(page);
  await expect(page.getByTestId("pilot-callsign")).toHaveText(CALLSIGN);
  await page.getByRole("button", { name: "Leave aircraft" }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("heading", { name: "AeroLink", level: 1 })).toBeVisible();
  expect(m.logoutPosts).toBe(1);
});

test("manual entry with a wrong code shows the error inline", async ({ page }) => {
  await setupPilot(page);
  await page.goto("/pilot/pair");
  await page.getByLabel("Aircraft ID").fill(AIRCRAFT_ID);
  await page.getByLabel("Pairing code").fill("nope");
  await page.getByRole("button", { name: "Pair", exact: true }).click();
  await expect(page.getByTestId("pair-error")).toContainText("no longer valid");
});

const FAKE_CAMERA = `
  navigator.mediaDevices.getUserMedia = async () => {
    const c = document.createElement("canvas"); c.width = 64; c.height = 64;
    c.getContext("2d").fillRect(0, 0, 64, 64);
    return c.captureStream(5);
  };`;

test("the in-app scanner pairs from a decoded QR link", async ({ page }) => {
  await page.addInitScript(FAKE_CAMERA);
  const m = await setupPilot(page, { ackVersion: DISCLAIMER_VERSION });
  await page.goto("/");
  await page.getByTestId("entry-pilot").click();
  await expect(page).toHaveURL(/\/pilot\/pair$/);
  await expect(page.getByTestId("scan-view")).toHaveAttribute("data-state", "on");
  // a code for another site is refused and scanning goes on
  await page.evaluate(() => ((window as any).__qrFake = "https://elsewhere.example/device/demo-01?code=GOODCODE01"));
  await expect(page.getByTestId("scan-message")).toHaveText("That code is for another site.");
  await page.evaluate((u) => ((window as any).__qrFake = `${location.origin}${u}`), pairUrl());
  await expect(page.getByRole("button", { name: "Settings" })).toBeVisible();
  await page.getByRole("button", { name: "I understand" }).click(); // pairing asks for the disclaimer again
  await openSettings(page);
  await expect(page.getByTestId("pilot-callsign")).toHaveText(CALLSIGN);
  expect(m.pairPosts).toEqual([{ aircraft_id: AIRCRAFT_ID, code: GOOD_CODE }]);
});

test("a camera that is turned off says so and manual entry still works", async ({ page }) => {
  await page.addInitScript(`navigator.mediaDevices.getUserMedia = async () => { throw new DOMException("no", "NotAllowedError"); };`);
  await setupPilot(page);
  await page.goto("/pilot/pair");
  await expect(page.getByTestId("scan-message")).toContainText("Camera permission is off");
  await expect(page.getByRole("button", { name: "Try the camera again" })).toBeVisible();
  await expect(page.getByLabel("Aircraft ID")).toBeVisible();
});

test("/pilot without a pairing goes to the landing page", async ({ page }) => {
  await setupPilot(page);
  await page.goto("/pilot");
  await expect(page).toHaveURL(/\/$/);
});

// ------------------------------------------------------------------------------------ session ending

test("a 401 in the middle of the session sends the pilot to the landing page with a message", async ({ page }) => {
  const m = await openPilot(page);
  m.expire = true;
  await pickDestination(page, "Orlando Executive Airport");
  await expect(page).toHaveURL(/\/\?notice=expired$/);
  await expect(page.getByTestId("landing-notice")).toContainText("Your pilot session ended");
});

test("the socket closing with 4401 (code rotated) also ends the session", async ({ page }) => {
  const m = await openPilot(page);
  await openSettings(page);
  await expect(page.getByTestId("connection")).toHaveAttribute("data-state", "live");
  m.endSession();
  await expect(page.getByTestId("landing-notice")).toBeVisible();
});

// ------------------------------------------------------------------------------------- disclaimer

test("the pilot disclaimer shows on first pairing, not after a reload, and again after re-pairing", async ({ page }) => {
  const m = await setupPilot(page, { paired: false });
  await page.goto(pairUrl());
  const modal = page.getByTestId("disclaimer-modal");
  await expect(modal).toBeVisible();
  await expect(page.getByTestId("disclaimer-text")).toHaveText(m.disclaimer.pilot);
  await page.getByRole("button", { name: "I understand" }).click();
  await expect(modal).toBeHidden();
  expect(m.ackPosts).toEqual([{ version: DISCLAIMER_VERSION }]);

  await page.reload();
  await expect(page.getByRole("button", { name: "Settings" })).toBeVisible();
  await expect(modal).toBeHidden();

  await openSettings(page);
  await page.getByRole("button", { name: "Leave aircraft" }).click();
  await page.goto(pairUrl());
  await expect(modal).toBeVisible();
});

test("the disclaimer cannot be skipped: nothing else is usable until it is acknowledged", async ({ page }) => {
  await setupPilot(page, { paired: true, ackVersion: null });
  await page.goto("/pilot");
  await expect(page.getByTestId("disclaimer-modal")).toBeVisible();
  await expect(page.getByRole("button", { name: "I understand" })).toBeFocused();
});

// -------------------------------------------------------------------------- alternatives and compare

test("recommended differs from shortest: badges, both routes on the map, T/P/lambda/C for both, the explanation", async ({ page }) => {
  await openPilot(page);
  await mapReady(page);
  await expect(page.getByTestId("origin")).toHaveText("Lakeland Linder Intl Airport");
  await page.getByRole("button", { name: "Destinations", exact: true }).click();
  await expect(page.getByTestId("destinations").getByRole("button", { name: "Lakeland Linder Intl Airport" })).toHaveCount(0); // not its own destination
  await page.getByRole("button", { name: "Back", exact: true }).click();
  await requestOrlando(page);

  const rec = page.getByTestId("option-recommended");
  const short = page.getByTestId("option-shortest");
  await expect(rec).toContainText("Recommended");
  await expect(rec).not.toContainText("Shortest path");
  await expect(short).toContainText("Shortest path");
  await expect(short).not.toContainText("Recommended");
  await expect(page.getByTestId("agree")).toHaveCount(0);
  await expect(rec).toContainText("AI-predicted congestion: Moderate");
  await expect(short).toContainText("AI-predicted congestion: Heavy");
  await expect(rec).toContainText("AI-predicted arrival");
  await expect(rec).toContainText("(likely ");
  await expect(rec).toContainText("25 min");

  // the map draws every option: one identity line each, the recommended one heavier, plus colored segments
  await expect.poll(async () => (await drawnRoutes(page)).filter((r) => r.id.endsWith(":base")).length).toBe(3);
  const lines = await drawnRoutes(page);
  const base = (id: string) => lines.find((l) => l.id === `${id}:base`)!;
  expect(base(OPT_AI).color).toBe("#1a73e8");
  expect(base(OPT_SHORT).color).toBe("#8430ce");
  expect(base(OPT_AI).width).toBeGreaterThan(base(OPT_SHORT).width);
  expect(lines.some((l) => l.id.startsWith(`${OPT_SHORT}:seg`) && l.color === "#d93025")).toBe(true); // heavy leg drawn red

  await openWhy(page);
  const cmp = page.getByTestId("compare");
  await expect(cmp.getByTestId("col-recommended")).toHaveText("Recommended (advisory)");
  await expect(cmp.getByTestId("col-shortest")).toHaveText("Shortest path");
  const row = (label: string) => cmp.getByRole("row", { name: new RegExp(label) });
  await expect(row("Travel time T")).toContainText("25 min");
  await expect(row("Travel time T")).toContainText("23 min");
  await expect(row("Congestion penalty P")).toContainText("0.05");
  await expect(row("Congestion penalty P")).toContainText("0.80");
  await expect(row("Weight λ")).toContainText("600");
  await expect(row("Total cost C")).toContainText("1530 s");
  await expect(row("Total cost C")).toContainText("1860 s");
  await expect(cmp.getByTestId("explanation")).toHaveText(EXPLANATION);
  await expect(page.getByTestId("segments")).toContainText("Light");
});

test("choosing another option moves the segments list and the highlighted route", async ({ page }) => {
  await openPilot(page);
  await mapReady(page);
  await requestOrlando(page);
  await page.getByTestId("option-shortest").click();
  await openWhy(page);
  await expect(page.getByTestId("segments")).toContainText("Heavy");
  await expect.poll(async () => (await drawnRoutes(page)).find((l) => l.id === `${OPT_SHORT}:base`)?.width).toBe(9);
});

test("recommended equals shortest: the page says the AI agrees with the shortest path", async ({ page }) => {
  const m = await openPilot(page);
  m.routeOptions = agreeingOption;
  await requestOrlando(page);
  await expect(page.getByTestId("agree").first()).toHaveText("AI agrees with shortest path");
  await expect(page.getByTestId("option-recommended")).toContainText("Shortest path");
  await openWhy(page);
  await expect(page.getByTestId("compare").getByTestId("col-both")).toBeVisible();
});

test("a degraded response shows the notice", async ({ page }) => {
  const m = await openPilot(page);
  m.routeOver = { degraded: true, forecaster: "cv" };
  await requestOrlando(page);
  await expect(page.getByTestId("degraded")).toHaveText("Prediction model unavailable: ranking uses a simple baseline");
});

test("destination search filters the list", async ({ page }) => {
  await openPilot(page);
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await expect(page.getByRole("searchbox", { name: "Search destinations" })).toBeFocused();
  await expect(page.getByTestId("destinations").getByRole("button")).toHaveCount(5);
  await page.getByRole("searchbox", { name: "Search destinations" }).fill("tampa");
  await expect(page.getByTestId("destinations").getByRole("button")).toHaveCount(1);
  await page.getByRole("searchbox", { name: "Search destinations" }).fill("zzz");
  await expect(page.getByText("No matching site.")).toBeVisible();
});

// ----------------------------------------------------------------------------------- errors and retry

test("no route shows an inline message and another destination can be tried", async ({ page }) => {
  const m = await openPilot(page);
  m.routeOptions = () => [];
  m.routeOver = { reason: "the aircraft has no position yet" };
  await pickDestination(page, "Orlando Executive Airport");
  await expect(page.getByTestId("plan-error")).toContainText("No route found: the aircraft has no position yet");
  m.routeOptions = twoOptions;
  m.routeOver = {};
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByTestId("options")).toBeVisible();
  await expect(page.getByTestId("plan-error")).toHaveCount(0);
});

test("a 500 and a network error each show a message and retry works", async ({ page }) => {
  const m = await openPilot(page);
  m.routeFail = { status: 500, body: { detail: { error: "internal", message: "boom" } } };
  await pickDestination(page, "Orlando Executive Airport");
  await expect(page.getByTestId("plan-error")).toContainText("AeroLink had a problem (HTTP 500)");
  m.routeFail = { status: 0, body: null };
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByTestId("plan-error")).toContainText("Can't reach AeroLink");
  m.routeFail = null;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByTestId("options")).toBeVisible();
});

test("a 422 on the route request is shown with the API's words", async ({ page }) => {
  const m = await openPilot(page);
  m.routeFail = { status: 422, body: { detail: { error: "not_a_destination", message: "ev-x is not a site an aircraft can fly to" } } };
  await pickDestination(page, "Orlando Executive Airport");
  await expect(page.getByTestId("plan-error")).toContainText("That destination isn't available");
});

test("starting a flight: 409 (simulator warming up) and 422 (not flyable) show clear messages; retry works", async ({ page }) => {
  const m = await openPilot(page);
  await requestOrlando(page);
  m.flightFail = { status: 409, body: { detail: { error: "sim_unavailable", message: "not ready" } } };
  await page.getByRole("button", { name: "Go", exact: true }).click();
  await expect(page.getByTestId("plan-error")).toContainText("still starting");
  m.flightFail = { status: 422, body: { detail: { error: "route_not_flyable", message: "no" } } };
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByTestId("plan-error")).toContainText("can't fly this route");
  // the options are still there: pick another and go
  await page.getByTestId("option-shortest").click();
  m.flightFail = null;
  await page.getByRole("button", { name: "Go", exact: true }).click();
  await expect(page.getByTestId("flight-panel")).toBeVisible();
  expect(m.flightPosts.at(-1).option_id).toBe(OPT_SHORT);
});

// --------------------------------------------------------------------------- select, fly, end, land

test("select posts the option id and the request id; the flight shows live ETA and route congestion; End flight asks first", async ({ page }) => {
  const m = await openPilot(page);
  await mapReady(page);
  await requestOrlando(page);
  await page.getByRole("button", { name: "Go", exact: true }).click();
  await expect(page.getByTestId("flight-panel")).toContainText("Flying to Orlando Executive Airport");
  expect(m.flightPosts).toHaveLength(1);
  expect(m.flightPosts[0]).toMatchObject({ schema_version: "5.0", aircraft_id: AIRCRAFT_ID, option_id: OPT_AI, request_id: m.routePosts.at(-1).request_id });
  await expandTrip(page);
  await expect(page.getByTestId("eta-predicted")).toBeVisible();
  await expect(page.getByTestId("eta-shift")).toHaveText("30 s later");
  await page.getByRole("button", { name: /congestion ahead/ }).click();
  await expect(page.getByTestId("flight-segments").locator("li")).toHaveCount(8);
  // the map keeps only the flight's route now
  await expect.poll(async () => new Set((await drawnRoutes(page)).map((r) => r.id.split(":")[0])).size).toBe(1);

  // a live update: ETA slips and the aircraft moves
  m.flight = { ...m.flight!, live_eta: new Date(Date.parse(m.flight!.predicted_eta) + 120_000).toISOString() };
  m.aircraft = { ...m.aircraft, lon: -81.9, lat: 28.05 };
  m.push();
  await expect(page.getByTestId("eta-shift")).toHaveText("2 min later");
  await expect
    .poll(async () => {
      const d: any = await page.evaluate(async () => (await (window as any).__map.getSource("aircraft").getData()));
      return d.features.find((f: any) => f.properties.id === "demo-01")?.geometry.coordinates;
    })
    .toEqual([-81.9, 28.05]);

  // End flight (demo, before landing): confirm, and "Keep flying" changes nothing
  await page.getByRole("button", { name: "End flight" }).click();
  await expect(page.getByRole("alertdialog")).toContainText("End this simulated flight?");
  await page.getByRole("button", { name: "Keep flying" }).click();
  await expect(page.getByRole("alertdialog")).toHaveCount(0);
  expect(m.endPosts).toHaveLength(0);
  await page.getByRole("button", { name: "End flight" }).click();
  await page.getByRole("button", { name: "Yes, end flight" }).click();
  await expect(page.getByRole("heading", { name: "Favorites" })).toBeVisible();
  expect(m.endPosts).toEqual(["c0ffee00-1234-4abc-8def-0123456789ab"]);
  await expect(page.getByTestId("result-card")).toHaveCount(0);
  // a later snapshot that is idle again keeps it idle
  m.push();
  await expect(page.getByRole("heading", { name: "Favorites" })).toBeVisible();
  await expect(page.getByTestId("result-card")).toHaveCount(0);
});

test("an unreachable End flight shows its error and the flight stays", async ({ page }) => {
  const m = await openPilot(page);
  await requestOrlando(page);
  await page.getByRole("button", { name: "Go", exact: true }).click();
  m.endFail = { status: 500, body: { detail: { error: "internal", message: "x" } } };
  await expandTrip(page);
  await page.getByRole("button", { name: "End flight" }).click();
  await page.getByRole("button", { name: "Yes, end flight" }).click();
  await expect(page.getByTestId("flight-error")).toContainText("Could not end the flight");
  await expect(page.getByTestId("flight-panel")).toBeVisible();
});

test("a unit aircraft's planned flight is ended without the simulation prompt", async ({ page }) => {
  const m = await openPilot(page, { kind: "unit" });
  m.flight = flightOf(twoOptions()[0]!, "planned");
  await page.reload();
  await expect(page.getByTestId("flight-panel")).toContainText("Flight planned to Orlando Executive Airport");
  await expandTrip(page);
  await expect(page.getByTestId("eta-live")).toHaveText("not available yet");
  await page.getByRole("button", { name: "End flight" }).click();
  await expect(page.getByRole("heading", { name: "Favorites" })).toBeVisible();
  expect(m.endPosts).toHaveLength(1);
});

test("landing, AI route faster: the result card shows predicted vs actual and the simulated alternative", async ({ page }) => {
  const m = await openPilot(page);
  await requestOrlando(page);
  await page.getByRole("button", { name: "Go", exact: true }).click();
  await expect(page.getByTestId("flight-panel")).toBeVisible();
  m.land(true);
  const card = page.getByTestId("result-card");
  await expect(card).toContainText("Landed at Orlando Executive Airport");
  await expect(page.getByTestId("result-predicted")).toHaveText(/\d{1,2}:\d{2}/);
  await expect(page.getByTestId("result-actual")).toHaveText(/\d{1,2}:\d{2}/);
  await expect(page.getByTestId("result-time")).toHaveText("25 min");
  await expect(page.getByTestId("result-alternative")).toHaveText("On the shortest route this flight would have taken 27 min (simulated).");
  await expect(page.getByTestId("result-difference")).toHaveText("The route flown was 2 min faster than the shortest route (simulated comparison).");
  await expect(page.getByTestId("result-flown")).toHaveText("Recommended");
  await expect(card).toContainText("simulation");
  // ready for a new request: the destination is the new origin
  await card.getByRole("button", { name: /New request from Orlando Executive Airport/ }).click();
  await expect(page.getByTestId("origin")).toHaveText("Orlando Executive Airport");
  await page.getByRole("button", { name: "Destinations", exact: true }).click();
  const dests = page.getByTestId("destinations");
  await expect(dests.getByRole("button", { name: "Orlando Executive Airport" })).toHaveCount(0);
  await expect(dests.getByRole("button", { name: "Lakeland Linder Intl Airport" })).toBeVisible();
  m.push();
  await expect(page.getByTestId("result-card")).toHaveCount(0);
});

test("landing, AI route not faster: the card says so just as plainly", async ({ page }) => {
  const m = await openPilot(page);
  await requestOrlando(page);
  await page.getByRole("button", { name: "Go", exact: true }).click();
  await expect(page.getByTestId("flight-panel")).toBeVisible();
  m.land(false);
  await expect(page.getByTestId("result-time")).toHaveText("27 min");
  await expect(page.getByTestId("result-alternative")).toHaveText("On the shortest route this flight would have taken 25 min (simulated).");
  await expect(page.getByTestId("result-difference")).toHaveText("The route flown was 2 min slower than the shortest route (simulated comparison).");
});

async function flyAndLand(page: import("@playwright/test").Page, m: Awaited<ReturnType<typeof openPilot>>, faster: boolean, kind: ResultCase) {
  await requestOrlando(page);
  await page.getByRole("button", { name: "Go", exact: true }).click();
  await expect(page.getByTestId("flight-panel")).toBeVisible();
  m.land(faster, kind);
  await expect(page.getByTestId("result-card")).toBeVisible();
}

test("result card, alternative = recommended (the pilot flew the shortest path): names the roles, no claim about the AI", async ({ page }) => {
  const m = await openPilot(page);
  await flyAndLand(page, m, true, "shortest-vs-ai");
  await expect(page.getByTestId("result-flown")).toHaveText("Shortest path");
  await expect(page.getByTestId("result-alternative")).toHaveText("On the AI-recommended route this flight would have taken 27 min (simulated).");
  await expect(page.getByTestId("result-difference")).toHaveText("The route flown was 2 min faster than the AI-recommended route (simulated comparison).");
});

test("result card, flown route was both recommended and shortest: the alternative is the next-best route, never 'the AI route'", async ({ page }) => {
  const m = await openPilot(page);
  await flyAndLand(page, m, false, "both-vs-next-best");
  await expect(page.getByTestId("result-flown")).toHaveText("Recommended (also the shortest path)");
  await expect(page.getByTestId("result-alternative")).toHaveText("On the next-best route this flight would have taken 25 min (simulated).");
  await expect(page.getByTestId("result-difference")).toHaveText("The route flown was 2 min slower than the next-best route (simulated comparison).");
  await expect(page.getByTestId("result-card")).not.toContainText("AI-recommended route");
});

test("result card, alternative = shortest: shown with the shortest label", async ({ page }) => {
  const m = await openPilot(page);
  await flyAndLand(page, m, true, "ai-vs-shortest");
  await expect(page.getByTestId("result-flown")).toHaveText("Recommended");
  await expect(page.getByTestId("result-alternative")).toContainText("On the shortest route");
});

test("result card with no alternative shows the flight result and no comparison lines", async ({ page }) => {
  const m = await openPilot(page);
  await flyAndLand(page, m, true, "none");
  await expect(page.getByTestId("result-time")).toHaveText("25 min");
  await expect(page.getByTestId("result-no-alternative")).toHaveText("No comparison: no other option can be flown on one charge.");
  await expect(page.getByTestId("result-alternative")).toHaveCount(0);
  await expect(page.getByTestId("result-difference")).toHaveCount(0);
  await expect(page.getByTestId("result-card")).not.toContainText("simulat");
});

test("when the snapshot drops a landed flight, the result is fetched from GET /api/flights/{id}", async ({ page }) => {
  const m = await openPilot(page);
  await requestOrlando(page);
  await page.getByRole("button", { name: "Go", exact: true }).click();
  await expect(page.getByTestId("flight-panel")).toBeVisible();
  m.hideFlight = true;
  m.land(true);
  await expect(page.getByTestId("result-card")).toContainText("Landed at Orlando Executive Airport");
});

test("a reload while flying shows the flight again", async ({ page }) => {
  const m = await openPilot(page);
  await requestOrlando(page);
  await page.getByRole("button", { name: "Go", exact: true }).click();
  await expect(page.getByTestId("flight-panel")).toBeVisible();
  expect(m.flight).not.toBeNull();
  await page.reload();
  await expect(page.getByTestId("flight-panel")).toContainText("Flying to Orlando Executive Airport");
});

// ------------------------------------------------------------------------------------ accessibility

test("every button has an accessible name and the options are keyboard-navigable", async ({ page }) => {
  await openPilot(page);
  await requestOrlando(page);
  const unnamed = await page.evaluate(() =>
    [...document.querySelectorAll("button")].filter((b) => !(b.getAttribute("aria-label") || b.getAttribute("aria-labelledby") || b.textContent?.trim() || b.title)).map((b) => b.outerHTML),
  );
  expect(unnamed).toEqual([]);

  const first = page.getByRole("radio", { name: /Recommended/ });
  await first.focus();
  await expect(first).toBeChecked();
  await page.keyboard.press("ArrowDown");
  await expect(page.getByRole("radio", { name: /Shortest path/ })).toBeChecked();
  await expect(page.getByRole("radio", { name: /Shortest path/ })).toBeFocused();
  await page.keyboard.press("ArrowUp");
  await expect(first).toBeChecked();
  // Tab reaches the primary action and Enter uses the route
  await page.getByRole("button", { name: "Go", exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("flight-panel")).toBeVisible();
});
