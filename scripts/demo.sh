#!/usr/bin/env bash
# The AeroLink demo: start (or reuse) the stack, restart the demo scenario, print what to show, optionally run the
# full end-to-end demo check.
#   scripts/demo.sh [--speed N] [--check] [--throwaway]    start the stack and the demo; leave it running
#   scripts/demo.sh --down [--throwaway]                    stop it
#
#   --speed N     SIM_SPEED for the backend: simulated seconds per real second. Default: ceil(ai_travel_time_s / 150) from
#                 demo-route.json, clamped to 10..30, so the demo flight lands in about 2.5 minutes (about 18 today). Applied with a temporary compose override; your .env is never edited.
#   --check       run the Playwright demo test (web/tests/e2e/demo.e2e.ts: two browsers, steps 0 to 8, screenshots in
#                 web/test-results/demo/, or in $E2E_OUT) against the stack
#   --throwaway   for --check and --down only. Makes a temp env file with a throwaway Judge password (hashed with the
#                 backend's own CLI; the password goes to the test through the environment and nowhere else), runs its
#                 own compose project ($DEMO_PROJECT, default aerolink-demo) from a clean state, and deletes the temp
#                 file at the end. Your .env and your own compose project are never touched. --down --throwaway
#                 removes that project's containers and volumes.
#   Without --throwaway the script uses your own .env and compose project. It needs the Judge password to restart the
#   scenario (and for --check): it is read from $E2E_OPS_PASSWORD or typed at the terminal (hidden), never stored.
#
# Other variables: DEMO_BASE (without --throwaway: the stack's URL, default https://localhost),
#   DEMO_HTTP_PORT / DEMO_HTTPS_PORT (with --throwaway: host ports, default 80 / 443; use 8080 / 8443 when taken),
#   DEMO_PROJECT, E2E_OUT (screenshot folder).
# The demo origin/destination, aircraft and departure window are read from backend/eval-results/demo-route.json at run time.
set -uo pipefail
cd "$(dirname "$0")/.."

SPEED="" CHECK=0 THROWAWAY=0 DOWN=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --speed) SPEED="${2:?--speed needs a number}"; shift 2 ;;
    --check) CHECK=1; shift ;;
    --throwaway) THROWAWAY=1; shift ;;
    --down) DOWN=1; shift ;;
    -h | --help) sed -n 2,23p "$0"; exit 0 ;;
    *) echo "unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
done
[[ -z $SPEED || $SPEED =~ ^[0-9]+([.][0-9]+)?$ ]] && python3 -c "import sys; sys.exit(0 if float('${SPEED:-1}') > 0 else 1)" || { echo "--speed must be a positive number" >&2; exit 2; }
if [[ $THROWAWAY == 1 && $DOWN == 0 && $CHECK == 0 ]]; then
  echo "--throwaway is for --check and --down (its password is not kept, so nobody could log in to that stack)" >&2
  exit 2
fi
docker info >/dev/null 2>&1 || { echo "docker is not running" >&2; exit 1; }

ROUTE=backend/eval-results/demo-route.json
T="$(mktemp -d)"
cleanup() { rm -rf "$T"; unset PW E2E_OPS_PASSWORD; }
trap cleanup EXIT

PROJECT="${DEMO_PROJECT:-aerolink-demo}"
FILES=(-f compose.yaml)
[[ -f compose.override.yaml ]] && FILES+=(-f compose.override.yaml)

# ---------------------------------------------------------------- --down
if [[ $DOWN == 1 ]]; then
  if [[ $THROWAWAY == 1 ]]; then
    : >"$T/.env" # compose only needs the env_file to exist to stop a project
    AEROLINK_ENV_FILE="$T/.env" docker compose -p "$PROJECT" "${FILES[@]}" down -v --remove-orphans
  else
    docker compose "${FILES[@]}" down --remove-orphans
  fi
  exit $?
fi

[[ -f $ROUTE ]] || { echo "$ROUTE is missing: the demo route is written by the evaluation (EPIC-08)" >&2; exit 1; }
if [[ -z $SPEED ]]; then
  SPEED="$(python3 -c "import json,math; t=json.load(open('$ROUTE'))['ai_travel_time_s']; print(min(30, max(10, math.ceil(t/150))))")" || exit 1
  echo "== simulator speed $SPEED (default from the demo flight's length; --speed overrides)"
fi
[[ -d basemap ]] || echo "warning: basemap/ is missing; the map has no background (scripts/basemap.sh downloads it)" >&2

# ---------------------------------------------------------------- environment
if [[ $THROWAWAY == 1 ]]; then
  PW="$(python3 -c 'import secrets; print(secrets.token_urlsafe(16))')"
  HASH="$(printf '%s\n' "$PW" | (cd backend && uv run --quiet python -m aerolink.service.auth hash --stdin))" || { echo "could not hash the throwaway password (needs uv)" >&2; exit 2; }
  ENVF="$T/.env"
  scripts/dev-setup.sh --env-file "$ENVF" --skip-passwords >/dev/null || exit 2
  HTTP_PORT="${DEMO_HTTP_PORT:-80}" HTTPS_PORT="${DEMO_HTTPS_PORT:-443}"
  python3 - "$ENVF" "$HASH" "$HTTP_PORT" "$HTTPS_PORT" <<'PY'
import sys
path, h, http, https = sys.argv[1:5]
site = "https://localhost" if https == "443" else f"https://localhost:{https}"
new = {"OPS_JUDGE_PASSWORD_HASH": h, "HTTP_PORT": http, "HTTPS_PORT": https, "IMAGE_TAG": "demo", "AEROLINK_SITE": site}
out = []
for line in open(path).read().split("\n"):
    k = line.split("=", 1)[0]
    out.append(f"{k}={new[k]}" if k in new else line)
open(path, "w").write("\n".join(out))
PY
  export AEROLINK_ENV_FILE="$ENVF"
  DC=(docker compose -p "$PROJECT" "${FILES[@]}" --env-file "$ENVF")
  if [[ $HTTPS_PORT == 443 ]]; then BASE="https://localhost"; else BASE="https://localhost:$HTTPS_PORT"; fi
  echo "== clean state: removing any earlier $PROJECT stack"
  "${DC[@]}" down -v --remove-orphans >/dev/null 2>&1
else
  DC=(docker compose "${FILES[@]}")
  BASE="${DEMO_BASE:-https://localhost}"
  PW="${E2E_OPS_PASSWORD:-}"
  if [[ -z $PW ]]; then
    [[ -t 0 ]] || { echo "set E2E_OPS_PASSWORD, or run in a terminal: the Judge password is needed to restart the scenario" >&2; exit 2; }
    read -r -s -p "Judge password (hidden, not stored): " PW
    echo
  fi
fi

# SIM_SPEED reaches the backend through a temporary override (compose reads .env only as an env_file).
OV="$T/speed.yaml"
printf 'services:\n  backend:\n    environment:\n      SIM_SPEED: "%s"\n' "$SPEED" >"$OV"
DC+=(-f "$OV")

# ---------------------------------------------------------------- up
echo "== docker compose up (SIM_SPEED=$SPEED)"
"${DC[@]}" up -d --build --wait --wait-timeout 300 || { "${DC[@]}" ps; "${DC[@]}" logs --tail 40 backend; exit 1; }
echo "== waiting for $BASE/readyz"
ready=""
for _ in $(seq 1 60); do
  body="$(curl -ks --max-time 5 "$BASE/readyz" || true)"
  if printf '%s' "$body" | python3 -c 'import json,sys; sys.exit(0 if json.load(sys.stdin).get("ready") else 1)' 2>/dev/null; then ready=1; break; fi
  sleep 2
done
[[ -n $ready ]] || { echo "the stack did not become ready: $body" >&2; exit 1; }

# ---------------------------------------------------------------- restart the scenario (the check does it itself)
if [[ $CHECK == 0 ]]; then
  echo "== restarting the demo scenario (every demo aircraft goes home)"
  E2E_OPS_PASSWORD="$PW" python3 - "$BASE" "$ROUTE" <<'PY' || { echo "could not restart the scenario (wrong Judge password?)" >&2; exit 1; }
import http.cookiejar, json, os, ssl, sys, urllib.request

base, route = sys.argv[1], sys.argv[2]
scenario = json.load(open(route))["scenario"]
ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), urllib.request.HTTPSHandler(context=ctx))

def call(method, path, body):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method=method, headers={"Content-Type": "application/json"})
    with op.open(req, timeout=20) as r:
        return r.status

print("login:", call("POST", "/api/auth/login", {"username": "Judge", "password": os.environ["E2E_OPS_PASSWORD"]}))
print("PUT /api/scenario:", call("PUT", "/api/scenario", {"name": scenario}))
PY
  echo "   (the scripted traffic needs about 10 s to be ready: flights answer 409 sim_unavailable until then)"
fi

# ---------------------------------------------------------------- what to show
python3 - "$BASE" "$ROUTE" "$SPEED" <<'PY'
import json, sys

base, route, speed = sys.argv[1], sys.argv[2], float(sys.argv[3])
r = json.load(open(route))
mmss = lambda s: f"{int(s // 60)} min {int(s % 60):02d} s"
print()
print("AeroLink demo is running")
print(f"  Landing page        {base}/")
print(f"  Ops (log in)        {base}/login      user Judge, password given by the team")
print(f"  QR codes            {base}/ops/aircraft")
print(f"  Demo aircraft       {r['demo_aircraft_id']}   (scenario {r['scenario']}{', SYNTHETIC' if r.get('synthetic') else ''})")
print(f"  Demo route          {r['origin']} -> {r['destination']}")
w = r.get("window_s")
if w:
    print(f"  Request window      sim time {w[0]:.0f} to {w[1]:.0f} s after the scenario restart = {w[0] / speed:.0f} to {w[1] / speed:.0f} s of real time at speed {speed:g}")
else:
    print("  Request window      none recorded in demo-route.json: the demo has no window (see EPIC-08)")
t = r["ai_travel_time_s"]
print(f"  Expected landing    about {mmss(t / speed)} after 'Use this route' at speed {speed:g} ({mmss(t)} of simulated time)")
print(f"  Recommended route   {' > '.join(r['ai_path'])}")
print(f"  Shortest path       {' > '.join(r['shortest_path'])}")
print()
print("  In-flight reroute demo (a second, short segment; the flight above is unchanged)")
print("    Aircraft          demo-04 (at ev-suntrax), pair it from its QR code")
print("    Wait              about 2 min after the restart, so the slow I-4 corridor has been observed")
print("    Route             ev-suntrax -> ev-water-st; pick Shortest path (the AI then recommends the Bartow detour itself; if it recommends the shortest route instead, take Recommended)")
print("    Then              Go; within about 5 s the popup 'Faster route available' offers the route via Bartow (about 8 min faster).")
print("                      Tap Switch before the aircraft reaches Lakeland; the result card says how much switching saved (simulated).")
print("    Not this one      ev-orl -> ev-water-st does not fit one charge")
print()
print("  The scenario restarts on every run of this script. Stop the stack with: scripts/demo.sh --down")
PY

# ---------------------------------------------------------------- --check
if [[ $CHECK == 1 ]]; then
  echo
  echo "== end-to-end demo check (Playwright, two browser contexts)"
  [[ -d web/node_modules ]] || (cd web && npm ci) || exit 1
  (cd web && npx playwright install chromium >/dev/null) || exit 1
  E2E_BASE="$BASE" E2E_OPS_PASSWORD="$PW" E2E_SPEED="$SPEED" E2E_OUT="${E2E_OUT:-$PWD/web/test-results/demo}" \
    bash -c 'cd web && npx playwright test -c tests/e2e/playwright.demo.config.ts'
  rc=$?
  echo "== demo check exit code: $rc (screenshots: ${E2E_OUT:-web/test-results/demo})"
  [[ $THROWAWAY == 1 ]] && echo "   stack left running; stop it with: scripts/demo.sh --down --throwaway"
  exit $rc
fi
