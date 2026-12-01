# Deploying AeroLink

## Running locally

`docker compose up -d --build` publishes Caddy on host ports 80 and 443. If something on the machine already holds or intercepts them (on the development Mac, port 443 is intercepted in front of Docker and TLS fails with "internal error"), set other ports in `.env` and use them in the URL: `HTTP_PORT=8080`, `HTTPS_PORT=8443`, then open `https://localhost:8443` (and set `AEROLINK_SITE=https://localhost:8443` so QR codes carry the port). The scripts take the same ports as variables: `E2E_HTTP_PORT` / `E2E_HTTPS_PORT` for `scripts/e2e.sh`, `DEMO_HTTP_PORT` / `DEMO_HTTPS_PORT` for `scripts/demo.sh --throwaway`, and `DEMO_BASE` for `scripts/demo.sh` without it.

## Upgrade runbook: the old stack on the Proxmox VM to this one

For the Debian VM that serves `aerolink.jr-cho.com` today. **You run these steps; no script or agent does.** The new
database starts empty: nothing from the old PostgreSQL (telemetry, flights, device registry, operator accounts) is
migrated, and the physical unit is re-provisioned in step 9. All commands run on the VM, in the folder with
`compose.yaml` (called `/opt/aerolink` below; use yours).

1. **Snapshot the VM** in Proxmox (VM, Snapshots, Take Snapshot). This is your rollback (step 10).
2. **Stop the old stack, keeping its data.** `cd /opt/aerolink && docker compose down`. Do **not** add `-v`: the old
   volumes (`pgdata`, `mosquitto-data`, `model-cache`, `caddy-data`) stay on disk until you decide to remove them.
   Keep a copy of the old settings: `cp .env .env.old-stack` (it holds secrets; keep it private).
3. **Get the new code.** `git pull` (or check out the branch or tag you are deploying). To use CI-built images instead
   of building on the VM, see [IMAGES.md](IMAGES.md) (`IMAGE_REGISTRY`, `IMAGE_TAG`, `docker compose pull`).
4. **Set up the settings and the Ops logins.** `scripts/dev-setup.sh --domain aerolink.jr-cho.com`. It keeps every value
   already set in `.env`, fills what is missing (a `PAIRING_SECRET` if there is none), and asks for the **Admin** and
   **Judge** passwords with hidden input (you type them; only their scrypt hashes are written). Variables of the old
   stack (`POSTGRES_*`, `MQTT_*`, `DASHBOARD_*`, `LLM_*`, ...) are not used any more: delete those lines to keep the file tidy.
5. **Check the domain.** `grep -E '^AEROLINK_(DOMAIN|SITE)=' .env` must show `AEROLINK_DOMAIN=aerolink.jr-cho.com` and
   `AEROLINK_SITE=https://aerolink.jr-cho.com` (the site is printed in the QR codes). Fix them in `.env` if not. With a
   real domain Caddy gets a Let's Encrypt certificate by itself, so ports 80 and 443 of the VM must be reachable from
   the internet. `AEROLINK_COOKIE_SECURE=1` stays as it is.
6. **Basemap.** `ls basemap/florida.pmtiles`; if it is missing, run `scripts/basemap.sh` (needs `pmtiles`; about 475 MB, once).
7. **Start the new stack.** `docker compose up -d --build`, then `docker compose ps` (both services `healthy` or `running`).
8. **Smoke checks.**
   - `curl -s https://aerolink.jr-cho.com/healthz` answers with `ok` true.
   - `curl -s https://aerolink.jr-cho.com/readyz` shows `"ready": true`, `"forecaster": "aerolink-gbm"` and both `Admin` and `Judge` under `ops_users_configured`.
   - In a browser: the landing page loads, **Ops** asks for a login, and `Judge` (or `Admin`) gets in after the disclaimer. `/ops` shows aircraft moving, and `/ops/aircraft` shows a QR code per demo aircraft.
   - Scan a demo QR with a real phone: see [Real-phone check](#real-phone-check).
9. **Re-provision the physical unit.** `docker compose exec backend python -m aerolink.service.devices provision <unit id> --callsign <CALLSIGN>`.
   It prints a new pairing code and a new **device token** once (save them). Copy the label out with
   `docker compose cp backend:/app/labels ./labels` and print it. Putting the new token (and the new address, if it changed) into the
   unit's firmware, which posts to `/api/telemetry` (see [contracts/README.md](../contracts/README.md#the-physical-units-telemetry-request)), is yours to do.
10. **Rollback.** Restore the Proxmox snapshot from step 1. That brings back the old stack, its `.env` and its data exactly as they were.

Only after you are sure about the new stack, remove the old data to free disk: `docker volume rm aerolink_pgdata aerolink_mosquitto-data aerolink_model-cache`
(this deletes it for good; the untracked `mosquitto/` folder in the checkout, with the old broker's certificates, can be deleted too).

## Real-phone check

The pilot's phone needs HTTPS for its camera, and this is the check that the QR flow works on a real device.

**On the server** (`https://aerolink.jr-cho.com`, a real certificate) nothing else is needed. **On a laptop**, use Tailscale:
`scripts/dev-setup.sh --domain :80`, set `AEROLINK_SITE=https://<your tailnet host>` in `.env`, `docker compose up -d --build`,
then `scripts/phone-https.sh start` (it changes the machine's `tailscale serve` configuration; `scripts/phone-https.sh stop` resets it).
The phone must be on the same tailnet.

1. Start the demo scenario fresh (so every demo aircraft is at its home pad): on the laptop run `scripts/demo.sh`, or in Ops use
   **Simulation scenario, Restart**. Wait about 10 seconds: choosing a route answers an error until the scripted traffic is ready.
   Log in to Ops on a laptop as `Judge`.
2. On the laptop open `/ops/aircraft` and show `demo-01`'s QR with **Show full screen**.
3. With the phone's camera scan it. The link `/device/demo-01?code=...` opens, shows "Connecting to demo-01...", then the Pilot
   dashboard with the callsign `DEMO01` in the header and the disclaimer; the code is not left in the address bar.
4. Tap **I understand**, pick a destination, **Find routes**, compare the options, **Use this route**. The aircraft moves on the map, and after landing the result card appears.
5. Also try the landing page, **Pilot**, with the in-app scanner (`/pilot/pair`), and typing the code by hand.
6. To check sign-out: on `/ops/aircraft` choose **Rotate code** for that aircraft. Within a few seconds the phone returns to the landing page with a message.

## Backups

All state is one SQLite file, `aerolink.db`, in the `aerolink-data` volume (`/app/backend/data/aerolink.db` inside the
`backend` container). It holds the aircraft registry, pairing and device-token hashes, paired screens, route requests,
flights and the last 7 days of telemetry.

Take a consistent copy with SQLite's online backup, which is safe while the service is running (this is what
`sqlite3 <db> ".backup <copy>"` does). The backend image has no `sqlite3` program, so the same backup is made with
Python's `sqlite3` module, which is in the image.

### Nightly backup (host cron, keeps 7 days)

Save as `/usr/local/bin/aerolink-backup.sh` (`chmod +x`). `APP` is the folder with `compose.yaml` and `.env`.

```sh
#!/bin/sh
set -eu
APP=/opt/aerolink
DEST=/var/backups/aerolink
cd "$APP"
mkdir -p "$DEST"
docker compose exec -T backend python -c "import sqlite3; s = sqlite3.connect('/app/backend/data/aerolink.db'); d = sqlite3.connect('/app/backend/data/backup.tmp'); s.backup(d); d.close()"
docker compose cp backend:/app/backend/data/backup.tmp "$DEST/aerolink-$(date +%F).db"
docker compose exec -T backend rm -f /app/backend/data/backup.tmp
find "$DEST" -name 'aerolink-*.db' -mtime +7 -delete
```

Run it every night at 03:15 (`/etc/cron.d/aerolink-backup`):

```
15 3 * * * root /usr/local/bin/aerolink-backup.sh >> /var/log/aerolink-backup.log 2>&1
```

Check a copy: `sqlite3 /var/backups/aerolink/aerolink-<date>.db "PRAGMA integrity_check"` prints `ok`.

### Restore

```sh
cd /opt/aerolink
docker compose stop backend
docker compose run --rm --no-deps --user root --entrypoint sh backend -c 'rm -f /app/backend/data/aerolink.db*'
docker compose cp /var/backups/aerolink/aerolink-<date>.db backend:/app/backend/data/aerolink.db
docker compose run --rm --no-deps --user root --entrypoint sh backend -c 'chown 10001 /app/backend/data/aerolink.db'
docker compose start backend
```

Ops sessions are in memory, so everyone logs in again after a restore. Pilot screens paired after the backup are gone.

### Also take VM snapshots

The cron copy protects the database only. Also take regular Proxmox VM snapshots (and one before each upgrade): they
cover `.env` (the pairing secret and the Ops password hashes), the Docker volumes and the host itself. Keep a copy of
`.env` somewhere safe as well: without `PAIRING_SECRET` the demo QR codes change.
