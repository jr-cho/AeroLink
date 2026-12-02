#!/usr/bin/env bash
# End-to-end check of the real stack through Caddy: compose up, wait for /readyz, API + WebSocket + pairing checks
# (scripts/e2e_check.py), compose down.
#   scripts/e2e.sh [--throwaway]   default. Makes a temp env file with a throwaway Judge password (never the repo's
#                                  .env), starts its own compose project, removes containers, volumes and the temp
#                                  file when done. This is what agents and CI run.
#   scripts/e2e.sh --real          uses the repo's own .env and the password you type at run time (E2E_OPS_PASSWORD
#                                  is read from the terminal, never stored). Leaves the volumes in place.
# Variables: E2E_PROJECT (compose project, default aerolink-e2e), E2E_HTTP_PORT / E2E_HTTPS_PORT (host ports,
#            default 80 / 443; use others when something else holds them), E2E_NO_BUILD=1 (skip --build).
set -uo pipefail
cd "$(dirname "$0")/.."
MODE=throwaway
case "${1:-}" in "" | --throwaway) ;; --real) MODE=real ;; *) echo "usage: $0 [--throwaway|--real]" >&2; exit 2 ;; esac
PROJECT="${E2E_PROJECT:-aerolink-e2e}"
BUILD="--build"; [[ -n ${E2E_NO_BUILD:-} ]] && BUILD=""

if [[ $MODE == throwaway ]]; then
  T="$(mktemp -d)"; ENVF="$T/.env"
  PW="$(python3 -c 'import secrets; print(secrets.token_urlsafe(16))')"
  HASH="$(printf '%s\n' "$PW" | (cd backend && uv run --quiet python -m aerolink.service.auth hash --stdin))" || { echo "could not hash the throwaway password (needs uv)" >&2; rm -rf "$T"; exit 2; }
  scripts/dev-setup.sh --env-file "$ENVF" --skip-passwords >/dev/null || { rm -rf "$T"; exit 2; }
  HTTP_PORT="${E2E_HTTP_PORT:-80}"; HTTPS_PORT="${E2E_HTTPS_PORT:-443}"
  python3 - "$ENVF" "$HASH" "$HTTP_PORT" "$HTTPS_PORT" <<'PY'
import sys
path, h, http, https = sys.argv[1:5]
out = []
for line in open(path).read().split("\n"):
    k = line.split("=", 1)[0]
    line = {"OPS_JUDGE_PASSWORD_HASH": f"OPS_JUDGE_PASSWORD_HASH={h}", "HTTP_PORT": f"HTTP_PORT={http}",
            "HTTPS_PORT": f"HTTPS_PORT={https}", "IMAGE_TAG": "IMAGE_TAG=e2e"}.get(k, line)
    out.append(line)
open(path, "w").write("\n".join(out))
PY
  export AEROLINK_ENV_FILE="$ENVF"
  DC=(docker compose -p "$PROJECT" --env-file "$ENVF")
  DOWN=(down -v --remove-orphans)
  export E2E_OPS_PASSWORD="$PW"
else
  [[ -t 0 ]] || { echo "--real asks for the Judge password on the terminal" >&2; exit 2; }
  read -r -s -p "Judge password: " E2E_OPS_PASSWORD; echo; export E2E_OPS_PASSWORD
  HTTPS_PORT="${E2E_HTTPS_PORT:-443}"
  DC=(docker compose)
  DOWN=(down --remove-orphans)
fi
cleanup() {
  "${DC[@]}" "${DOWN[@]}" >/dev/null 2>&1
  [[ -n ${T:-} ]] && rm -rf "$T"
  unset E2E_OPS_PASSWORD PW
}
trap cleanup EXIT

if [[ $HTTPS_PORT == 443 ]]; then export E2E_BASE="https://localhost"; else export E2E_BASE="https://localhost:$HTTPS_PORT"; fi
echo "== compose up ($MODE, project ${PROJECT})"
"${DC[@]}" up -d $BUILD --wait --wait-timeout 240 || { "${DC[@]}" ps; "${DC[@]}" logs --tail 40 backend; exit 1; }
"${DC[@]}" ps
echo "== checks against $E2E_BASE"
uv run --quiet --project backend python scripts/e2e_check.py
rc=$?
[[ $rc -ne 0 ]] && { echo "== backend log (last 40 lines)"; "${DC[@]}" logs --tail 40 backend; }
echo "== compose down"
exit $rc
