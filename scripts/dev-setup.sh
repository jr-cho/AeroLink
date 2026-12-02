#!/usr/bin/env bash
# One-time local setup. Idempotent; safe to re-run.
#   scripts/dev-setup.sh [--domain <d>] [--skip-passwords] [--env-file <path>] [--force]
#     --domain          sets AEROLINK_DOMAIN and derives AEROLINK_SITE (`:80` for scripts/phone-https.sh: then set
#                       AEROLINK_SITE to the tailnet URL yourself)
#     --skip-passwords  do not ask for the Ops passwords (CI, tests); the two hashes stay as they are
#     --env-file PATH   write PATH instead of ./.env (what tests use, so the real .env is never touched)
#     --force           allow changing a value that is already set; it asks before each change
# Does, in order:
#   1. creates the env file from .env.example if missing (mode 600)
#   2. fills in values that are still EMPTY (a random PAIRING_SECRET, AEROLINK_SITE from AEROLINK_DOMAIN).
#      A value that is already set is never changed without --force ("keep" is printed instead)
#   3. asks for the Admin and Judge passwords with hidden input and writes ONLY their scrypt hashes
# The env file is never printed or cat'ed: presence is tested with grep -q, values are written with a small python
# edit. The passwords are never echoed, logged or stored; the hash command reads them from stdin.
# Needs: openssl, python3, and for the hashes either uv (runs `python -m aerolink.service.auth hash --stdin` in
# backend/) or docker (runs the same command in the backend image: docker compose build backend).
# The prompts read stdin: a terminal when run by hand.
set -euo pipefail
cd "$(dirname "$0")/.."

ENV=.env DOMAIN="" SKIP_PW=0 FORCE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --domain) DOMAIN="${2:?--domain needs a value}"; shift 2 ;;
    --env-file) ENV="${2:?--env-file needs a path}"; shift 2 ;;
    --skip-passwords) SKIP_PW=1; shift ;;
    --force) FORCE=1; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

if [[ ! -f $ENV ]]; then
  ( umask 077; cp .env.example "$ENV" )
  echo "created $ENV from .env.example"
fi
chmod 600 "$ENV"

# has_key KEY: line exists.  has_value KEY: and its value is not empty ('' and "" count as empty).
has_key()   { grep -q "^$1=" "$ENV"; }
has_value() { has_key "$1" && ! grep -Eq "^$1=(''|\"\")?[[:space:]]*$" "$ENV"; }
get_value() { grep -m1 "^$1=" "$ENV" | cut -d= -f2-; }

# set_value KEY VALUE: replace the line if the key exists, else append. Value is passed via the environment.
set_value() {
  KEY="$1" VAL="$2" python3 - "$ENV" <<'PY'
import os, sys
path, key, val = sys.argv[1], os.environ["KEY"], os.environ["VAL"]
line = f"{key}={val}"
lines = open(path).read().split("\n")
for i, l in enumerate(lines):
    if l.startswith(key + "="):
        lines[i] = line
        break
else:
    if lines and lines[-1] == "":
        lines.pop()
    lines.append(line)
    lines.append("")
open(path, "w").write("\n".join(lines))
PY
}

# confirm "question": only with --force. Reads y/n from stdin.
confirm() {
  local a=""
  read -r -p "  $1 [y/N] " a || true
  [[ $a == y || $a == Y ]]
}

# fill KEY VALUE: set an empty value. Keep a same value. Keep a different value, unless --force and the user says yes.
fill() {
  local key="$1" val="$2"
  if ! has_value "$key"; then set_value "$key" "$val"; echo "  set $key"
  elif [[ "$(get_value "$key")" == "$val" ]]; then echo "  keep $key"
  elif [[ $FORCE == 1 ]] && confirm "change $key (it is already set)?"; then set_value "$key" "$val"; echo "  set $key"
  else echo "  keep $key (use --force to change it)"
  fi
}

echo "== $ENV"
if [[ -n $DOMAIN ]]; then
  fill AEROLINK_DOMAIN "$DOMAIN"
  [[ $DOMAIN == :* ]] || fill AEROLINK_SITE "https://$DOMAIN"
fi
dom="$(get_value AEROLINK_DOMAIN || true)"
if ! has_value AEROLINK_SITE; then
  if [[ -n ${dom:-} && $dom != :* ]]; then set_value AEROLINK_SITE "https://$dom"; else set_value AEROLINK_SITE "https://localhost"; fi
  echo "  set AEROLINK_SITE"
fi
if has_value PAIRING_SECRET && [[ $FORCE == 1 ]]; then fill PAIRING_SECRET "$(openssl rand -hex 32)"
elif has_value PAIRING_SECRET; then echo "  keep PAIRING_SECRET"
else set_value PAIRING_SECRET "$(openssl rand -hex 32)"; echo "  set PAIRING_SECRET"; fi

# hash_password: reads the password on stdin, prints the scrypt hash on stdout.
hash_password() {
  if command -v uv >/dev/null && [[ -d backend ]]; then
    (cd backend && uv run --quiet python -m aerolink.service.auth hash --stdin)
  elif command -v docker >/dev/null; then
    docker run --rm -i "${IMAGE_REGISTRY:-local}/aerolink-backend:${IMAGE_TAG:-dev}" python -m aerolink.service.auth hash --stdin
  else
    return 1
  fi
}

# ask_user NAME KEY: hidden prompt (twice), then store the hash. An existing hash is kept unless --force and yes.
ask_user() {
  local name="$1" key="$2" p1 p2 h
  if has_value "$key"; then
    if [[ $FORCE == 1 ]] && confirm "replace the $name password hash?"; then :; else echo "  keep $key"; return; fi
  fi
  while :; do
    read -r -s -p "  $name password: " p1; echo >&2
    read -r -s -p "  $name password again: " p2; echo >&2
    [[ -n $p1 && $p1 == "$p2" ]] && break
    echo "  empty or not matching, try again" >&2
  done
  if h="$(printf '%s\n' "$p1" | hash_password)" && [[ $h =~ ^scrypt:[0-9a-f]+:[0-9a-f]+$ ]]; then
    set_value "$key" "$h"; echo "  set $key (hash only)"
  else
    echo "  could not get a valid hash (need uv, or the backend image: docker compose build backend); $key not changed" >&2
  fi
  p1="" p2=""
}

echo "== Ops logins"
if [[ $SKIP_PW == 1 ]]; then
  echo "  --skip-passwords: OPS_ADMIN_PASSWORD_HASH and OPS_JUDGE_PASSWORD_HASH left as they are (/readyz lists who can log in)"
else
  ask_user Admin OPS_ADMIN_PASSWORD_HASH
  ask_user Judge OPS_JUDGE_PASSWORD_HASH
fi
echo "done. Next: scripts/basemap.sh, then docker compose up -d --build"
