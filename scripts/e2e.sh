#!/usr/bin/env bash
# End-to-end verification of the M6 exit criteria on the real stack (PLAN E7).
#   scripts/e2e.sh                 # down (keeps volumes), up --build, API checks, browser tests, restart/stop checks, table
#   E2E_SUITE=1 scripts/e2e.sh     # also run the whole backend pytest suite on the host (item 16; ~15 min)
#   E2E_MEDICAL_WINDOW_S=900 ...   # how long item 7 watches the medical_dispatch scenario (default 600)
#   E2E_NO_BUILD=1 ...             # skip `--build` (use the images already built)
#   E2E_PW_ARGS="--project=ai" E2E_ONLY=none ...   # a quick shake-down: only that browser project, no API checks
#   E2E_NATURAL=0 ...              # skip the demo_congestion natural-proposal check (up to 6 min)
# Results: .work/e2e-results/<run>/RESULTS.md (PASS/FAIL table), evidence/*.json, screenshots/, logs/.
#   E2E_BASE=http://localhost ...  # run over plain HTTP (needed while `tailscale serve` holds host port 443; see below)
#   E2E_RESTORE_DOMAIN=:80 ...     # AEROLINK_DOMAIN to bring Caddy back up with afterwards (the phone setup: plain HTTP behind
#                                  # `tailscale serve`); the run itself always uses AEROLINK_DOMAIN=localhost (https://localhost)
# The run uses its OWN unit (E2E_UNIT, default e2e-unit, callsign N998AL) with a throwaway broker login, never the phone-demo
# unit dev-test: re-registering dev-test would end the phone's session and invalidate its printed QR code.
# The stack is left RUNNING, started with the .env dashboard login (the run itself uses a throwaway login that is
# valid only until the final caddy restart). The run's own test events are purged at the end. Needs docker (OrbStack), mosquitto clients, uv, node + playwright.
set -uo pipefail
cd "$(dirname "$0")/.."
export PATH=/usr/local/bin:/opt/homebrew/sbin:/opt/homebrew/bin:$PATH
RUN="${E2E_RUN:-$(date +%Y%m%d-%H%M%S)}"
OUT="$PWD/.work/e2e-results/$RUN"; mkdir -p "$OUT/screenshots" "$OUT/logs"
# https://localhost (default) needs host port 443; while `tailscale serve` holds 443 for the phone, run over plain HTTP:
#   E2E_BASE=http://localhost scripts/e2e.sh     (Caddy then runs with AEROLINK_DOMAIN=:80, as the phone setup does)
export E2E_OUT="$OUT" E2E_BASE="${E2E_BASE:-https://localhost}"
RESTORE_DOMAIN="${E2E_RESTORE_DOMAIN-}"; if [[ $E2E_BASE == http://* ]]; then export AEROLINK_DOMAIN=:80; else export AEROLINK_DOMAIN=localhost; fi
E2E_UNIT="${E2E_UNIT:-e2e-unit}"; E2E_UNIT_CALLSIGN="${E2E_UNIT_CALLSIGN:-N998AL}"; export E2E_UNIT E2E_UNIT_CALLSIGN
E2E_UNIT_PASSWORD="$(openssl rand -hex 12)"; export E2E_UNIT_PASSWORD   # the run unit's throwaway broker login
START_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
# The test-only reroute trigger (AEROLINK_TEST_HOOKS=1, POST /api/ops/test/propose-reroute/{flight_id}) is switched on for this run
# only, through an override file that is never part of compose.yaml; the "final" phase and restore() switch it off again.
printf 'services:\n  backend:\n    environment:\n      AEROLINK_TEST_HOOKS: "1"\n' > "$OUT/hooks.override.yaml"
export COMPOSE_FILE="compose.yaml:$OUT/hooks.override.yaml"
E2E_USER="$(grep '^DASHBOARD_USER=' .env | cut -d= -f2-)"; export E2E_USER
E2E_PASS="e2e-$(openssl rand -hex 8)"; export E2E_PASS   # throwaway; the .env hash belongs to the real operator
DASHBOARD_PASSWORD_HASH="$(docker run --rm caddy:2 caddy hash-password --plaintext "$E2E_PASS" | tail -1)"; export DASHBOARD_PASSWORD_HASH
log() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$OUT/logs/e2e.log"; }

psql_run() { docker compose exec -T postgres psql -U aerolink -d aerolink -v ON_ERROR_STOP=1 -c "$1" >>"$OUT/logs/purge.log" 2>&1; }
purge() {  # the run's own test events: its unit's rows everywhere, its operator's acknowledgements, and what the run's stops caused
  psql_run "delete from events where aircraft_id='$E2E_UNIT' or acked_by='${E2E_OPS_USER:-e2e-ops}' or (at >= '$START_AT' and kind in ('watchdog','unit_offline'))"
  psql_run "delete from reroutes where aircraft_id='$E2E_UNIT' or created_at >= '$START_AT'"
  psql_run "delete from clearances where flight_id in (select flight_id from planned_flights where aircraft_id='$E2E_UNIT')"
  psql_run "delete from route_revisions where request_id in (select request_id from route_requests where aircraft_id='$E2E_UNIT')"
  for t in planned_flights route_requests telemetry; do psql_run "delete from $t where aircraft_id='$E2E_UNIT'"; done
  psql_run "delete from screen_sessions where device_id='$E2E_UNIT'"
  psql_run "delete from devices where id='$E2E_UNIT'"
}
restore() {  # leave the stack running with the real dashboard login from .env, the run's test data gone and the phone's domain back
  docker compose exec -T backend python -m aerolink.service.operators disable "${E2E_OPS_USER:-e2e-ops}" >>"$OUT/logs/e2e.log" 2>&1
  purge
  (cd mosquitto && { command -v mosquitto_passwd >/dev/null && mosquitto_passwd -D passwd "$E2E_UNIT" || docker run --rm -v "$PWD:/m" eclipse-mosquitto:2 mosquitto_passwd -D /m/passwd "$E2E_UNIT"; } >>"$OUT/logs/e2e.log" 2>&1; chmod 644 passwd)
  unset DASHBOARD_PASSWORD_HASH E2E_PASS E2E_OPS_PASS E2E_UNIT_PASSWORD COMPOSE_FILE SIM_SCENARIO   # hooks off, default scenario
  docker compose up -d backend sim >>"$OUT/logs/e2e.log" 2>&1
  if [[ -n $RESTORE_DOMAIN ]]; then export AEROLINK_DOMAIN="$RESTORE_DOMAIN"; else unset AEROLINK_DOMAIN; fi
  docker compose up -d caddy >>"$OUT/logs/e2e.log" 2>&1 && docker compose up -d --force-recreate mosquitto >>"$OUT/logs/e2e.log" 2>&1 \
    && log "stack left running (dashboard login from .env, domain ${AEROLINK_DOMAIN:-from .env}); test events purged"
}
trap restore EXIT

mosquitto/add-device.sh "$E2E_UNIT" "$E2E_UNIT_PASSWORD" >/dev/null 2>>"$OUT/logs/e2e.log" || { log "could not create the run unit's broker login"; exit 2; }
log "run $RUN: docker compose down (volumes kept) + up"
docker compose down >>"$OUT/logs/compose.log" 2>&1
BUILD=(--build); [[ ${E2E_NO_BUILD:-0} == 1 ]] && BUILD=()
docker compose up -d ${BUILD[@]+"${BUILD[@]}"} >>"$OUT/logs/compose.log" 2>&1 || { log "compose up failed"; tail -20 "$OUT/logs/compose.log"; exit 2; }
for _ in $(seq 1 90); do curl -fsk "$E2E_BASE/healthz" >/dev/null 2>&1 && break; sleep 3; done
# A flight the test unit left behind (volumes survive `down`) would hide the pilot screen's "Where to?": end it, reload.
docker compose exec -T postgres psql -U aerolink -d aerolink -c "update planned_flights set status='ended' where aircraft_id='$E2E_UNIT' and status in ('planned','active','off_route')" >>"$OUT/logs/compose.log" 2>&1
docker compose restart backend >>"$OUT/logs/compose.log" 2>&1
for _ in $(seq 1 90); do curl -fsk "$E2E_BASE/healthz" >/dev/null 2>&1 && break; sleep 3; done
# The ATC dashboard needs an operator login (G2): a throwaway operator, disabled again when the run ends.
E2E_OPS_USER="e2e-ops"; E2E_OPS_PASS="e2e-$(openssl rand -hex 8)"; export E2E_OPS_USER E2E_OPS_PASS
{ docker compose exec -T backend python -m aerolink.service.operators add "$E2E_OPS_USER" --name "E2E run" --password-stdin <<<"$E2E_OPS_PASS" \
  || docker compose exec -T backend python -m aerolink.service.operators passwd "$E2E_OPS_USER" --password-stdin <<<"$E2E_OPS_PASS"; } >>"$OUT/logs/compose.log" 2>&1
docker compose exec -T backend python -m aerolink.service.operators enable "$E2E_OPS_USER" >>"$OUT/logs/compose.log" 2>&1
log "stack healthy; letting the simulator ramp up"; sleep 30

(cd backend && uv run python ../scripts/e2e_check.py --out "$OUT" pre) 2>&1 | tee "$OUT/logs/pre.log"
# The API checks above plan flights for the test unit (e.g. item 15's revision-after-restart flight). The browser tests
# start from the pilot's idle screen, so end those flights again and reload the backend's in-memory flight table.
docker compose exec -T postgres psql -U aerolink -d aerolink -c "update planned_flights set status='ended' where aircraft_id='$E2E_UNIT' and status in ('planned','active','off_route')" >>"$OUT/logs/compose.log" 2>&1
docker compose restart backend >>"$OUT/logs/compose.log" 2>&1
for _ in $(seq 1 90); do curl -fsk "$E2E_BASE/healthz" >/dev/null 2>&1 && break; sleep 3; done
log "browser tests"
(cd web && npx playwright test -c tests/e2e/playwright.config.ts ${E2E_PW_ARGS:-}) 2>&1 | tee "$OUT/logs/playwright.log"
(cd backend && uv run python ../scripts/e2e_check.py --out "$OUT" post) 2>&1 | tee "$OUT/logs/post.log"
# One natural proposal: the demo_congestion scenario (data only) makes the real engine propose a reroute without the hook.
if [[ ${E2E_NATURAL:-1} == 1 ]]; then
  log "natural proposal: simulator on demo_congestion"
  SIM_SCENARIO=demo_congestion docker compose up -d --force-recreate sim >>"$OUT/logs/compose.log" 2>&1
  (cd backend && uv run python ../scripts/e2e_check.py --out "$OUT" natural) 2>&1 | tee "$OUT/logs/natural.log"
  docker compose up -d --force-recreate sim >>"$OUT/logs/compose.log" 2>&1   # back to the default scenario
fi
# Hooks off again: the endpoint must be gone (404) before the table is written.
unset COMPOSE_FILE
docker compose up -d backend >>"$OUT/logs/compose.log" 2>&1
for _ in $(seq 1 90); do curl -fsk "$E2E_BASE/healthz" >/dev/null 2>&1 && break; sleep 3; done
(cd backend && uv run python ../scripts/e2e_check.py --out "$OUT" final) 2>&1 | tee "$OUT/logs/final.log"
if [[ ${E2E_SUITE:-0} == 1 ]]; then (cd backend && uv run python ../scripts/e2e_check.py --out "$OUT" suite) 2>&1 | tee "$OUT/logs/suite.log"; fi
(cd backend && uv run python ../scripts/e2e_check.py --out "$OUT" report); rc=$?
log "results: $OUT/RESULTS.md (exit $rc)"
exit $rc
