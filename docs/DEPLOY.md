# Deploying AeroLink

This runbook covers a first deployment, container images, upgrades, the phone test and backups. You run these steps. No script deploys for you. All commands run on the server, in the folder that holds `compose.yaml` (called `/opt/aerolink` here, so use your own path).

## Deploy for the first time

1. Install Docker Engine with Compose v2, `git`, `openssl`, `python3`, `curl`, `tar` and [`pmtiles`](https://docs.protomaps.com/pmtiles/cli).
2. Make sure the domain points at the server and that ports 80 and 443 are reachable from the internet. Caddy then gets a Let's Encrypt certificate by itself.
3. Clone the repository: `git clone git@github.com:jr-cho/AeroLink.git /opt/aerolink`, then `cd /opt/aerolink`.
4. Create `.env`: `scripts/dev-setup.sh --domain <domain>`. The script keeps every value already set and fills in what is missing (a random `PAIRING_SECRET` and `AEROLINK_SITE`). It asks twice for the `Admin` and `Judge` passwords with hidden input. It writes only their scrypt hashes. If `uv` is not installed, run `docker compose build backend` first.
5. Make sure the domain settings are right: `grep -E '^AEROLINK_(DOMAIN|SITE)=' .env` must show `AEROLINK_DOMAIN=<domain>` and `AEROLINK_SITE=https://<domain>`. The site value appears in the QR codes. Keep `AEROLINK_COOKIE_SECURE=1`.
6. Download the basemap if `basemap/florida.pmtiles` does not exist: `scripts/basemap.sh`. It takes about 475 MB and runs once.
7. Start the stack: `docker compose up -d --build`. Then run `docker compose ps` and make sure both services show `healthy` or `running`.
8. Make sure the server works.
   - `curl -s https://<domain>/healthz` answers with `ok` true.
   - `curl -s https://<domain>/readyz` shows `"ready": true`, `"forecaster": "aerolink-gbm"` and both `Admin` and `Judge` under `ops_users_configured`.
   - In a browser, the landing page loads and **Ops** asks for a login. `Judge` or `Admin` gets in after the disclaimer. `/ops` shows a QR code per demo aircraft and a Simulation panel.
9. Run the [phone test](#phone-test).

To run on a laptop, skip `--domain` and open `https://localhost`. If something else holds port 80 or 443, set `HTTP_PORT` and `HTTPS_PORT` in `.env` (for example 8080 and 8443). Then open `https://localhost:8443`. Set `AEROLINK_SITE=https://localhost:8443` so QR codes carry the port. The scripts read their own port variables: `E2E_HTTP_PORT` and `E2E_HTTPS_PORT` for `scripts/e2e.sh`, `DEMO_HTTP_PORT` and `DEMO_HTTPS_PORT` for `scripts/demo.sh --throwaway`, and `DEMO_BASE` for `scripts/demo.sh` without it.

## Container images

CI (`.github/workflows/images.yml`) builds two images for `linux/amd64` and pushes them to GitHub Container Registry (GHCR). It also pushes to Google Artifact Registry when the repository variables named in the workflow header are set. The backend image is about 1.3 GB, mostly Python scientific libraries.

| Image | Content |
|---|---|
| `ghcr.io/jr-cho/aerolink-backend` | API, WebSockets, forecasts, route engine, QR pairing, Ops login and the in-process simulator. SQLite is its database. |
| `ghcr.io/jr-cho/aerolink-caddy` | The built React app, the proxy for `/api` and `/ws`, and TLS. It has no login of its own. |

**Tags.** Every push to `main` builds and pushes images tagged `<commit sha>` and `main`. A pull request builds the images and does not push them. To push from another branch, open Actions, then Images, then **Run workflow**, and pick the branch. GitHub offers this only for a workflow file that is on `main`. The images then carry the tags `<commit sha>` and the branch name.

**Pull on the server.** Compose names the images `${IMAGE_REGISTRY}/aerolink-<name>:${IMAGE_TAG}`. If the packages are private, log in with a token that has `read:packages`.

```sh
docker login ghcr.io -u jr-cho
IMAGE_REGISTRY=ghcr.io/jr-cho IMAGE_TAG=<tag> docker compose pull
IMAGE_REGISTRY=ghcr.io/jr-cho IMAGE_TAG=<tag> docker compose up -d
```

**Files the images do not hold.** Copy these from the repository: `compose.yaml`, `.env` (made by `scripts/dev-setup.sh`, never committed) and `basemap/` (made by `scripts/basemap.sh`). To make compose read another env file, set `AEROLINK_ENV_FILE=<path>`.

**Service notes.**
- The backend reads `.env`, runs the database migration at start-up and loads the models. It listens on port 8000 on the host's loopback only. Never expose port 8000 to the internet.
- The backend health check is `GET /healthz`. `GET /readyz` also reports which Ops users can log in.
- Caddy forwards `/api`, `/ws`, `/healthz` and `/readyz` to the backend.
- Behind `tailscale serve` (`scripts/phone-https.sh`), set `AEROLINK_DOMAIN=:80` so Caddy serves plain HTTP, set `AEROLINK_SITE=https://<your tailnet host>` and keep `AEROLINK_COOKIE_SECURE=1`.
- The images are `linux/amd64` only. An ARM server needs an arm64 build in CI.

## Upgrade

1. Take a snapshot of the server or a database backup (see [Backups](#backups)). This is your rollback.
2. Get the new code: `git pull`, or check out the branch or tag you deploy. To use CI-built images instead of building on the server, follow [Pull on the server](#container-images).
3. Run `scripts/dev-setup.sh` again. It keeps every value already set in `.env` and fills in new ones.
4. Start the stack: `docker compose up -d --build`. Run `docker compose ps`, then repeat the checks in step 8 of [Deploy for the first time](#deploy-for-the-first-time).
5. To roll back, restore the snapshot from step 1. If you took only a database backup, check out the previous code and follow [Restore](#restore).

## Physical unit

Provision a unit on the running stack. The command prints a pairing code and a device token once, and the service stores only their hashes. Save both.

```sh
docker compose exec backend python -m aerolink.service.devices provision <unit id> --callsign <CALLSIGN>
docker compose cp backend:/app/labels ./labels
```

The second command copies the QR label (SVG and PNG) out of the container. Print it. Put the token and the site address into the unit's firmware, which posts to `/api/telemetry`. See [contracts/README.md](../contracts/README.md#the-physical-units-telemetry-request) for the request.

## Phone test

A pilot's phone needs HTTPS for its camera. This test makes sure the QR flow works on a real device.

On the server, the Let's Encrypt certificate is enough. On a laptop, use Tailscale. The phone must be on the same tailnet.

1. Run `scripts/dev-setup.sh --domain :80`, set `AEROLINK_SITE=https://<your tailnet host>` in `.env`, and run `docker compose up -d --build`.
2. Run `scripts/phone-https.sh start`. It changes the machine's `tailscale serve` configuration, and `scripts/phone-https.sh stop` resets it.
3. Start the demo scenario fresh, so every demo aircraft sits at its home pad. Run `scripts/demo.sh`, or select **Restart** in the Ops Simulation panel. Wait about 10 seconds, because a route request answers with an error until the scripted traffic is ready.
4. On a laptop, log in to Ops as `Judge`, open `/ops` and select **Show full screen** for `demo-01`.
5. Scan the QR with the phone's camera. The link `/device/demo-01?code=...` opens and shows "Connecting to demo-01...". Then the Pilot dashboard appears with the callsign `DEMO01` in the header and the disclaimer. The address bar no longer holds the code.
6. Tap **I understand**, pick a destination, tap **Find routes**, compare the options and tap **Use this route**. The aircraft moves on the map, and the result card appears after landing.
7. Pair also from the landing page with **Pilot** and the in-app scanner (`/pilot/pair`), and by typing the code.
8. Test sign-out. On `/ops`, select **Rotate code** for that aircraft. Within a few seconds, the phone returns to the landing page with a message.

## Backups

One SQLite file, `aerolink.db`, holds all state. It lives in the `aerolink-data` volume (`/app/backend/data/aerolink.db` in the `backend` container). It holds the aircraft registry, pairing and device-token hashes, paired screens, route requests and flights. It also holds the last 7 days of telemetry.

SQLite's online backup makes a consistent copy while the service runs. The backend image has no `sqlite3` program, so the backup uses Python's `sqlite3` module inside the image.

### Nightly backup

This host cron job keeps 7 days of copies. Save the script as `/usr/local/bin/aerolink-backup.sh` and run `chmod +x` on it. `APP` is the folder with `compose.yaml` and `.env`.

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

Run it every night at 03:15 with `/etc/cron.d/aerolink-backup`:

```
15 3 * * * root /usr/local/bin/aerolink-backup.sh >> /var/log/aerolink-backup.log 2>&1
```

To test a copy, run `sqlite3 /var/backups/aerolink/aerolink-<date>.db "PRAGMA integrity_check"`. It prints `ok`.

### Restore

```sh
cd /opt/aerolink
docker compose stop backend
docker compose run --rm --no-deps --user root --entrypoint sh backend -c 'rm -f /app/backend/data/aerolink.db*'
docker compose cp /var/backups/aerolink/aerolink-<date>.db backend:/app/backend/data/aerolink.db
docker compose run --rm --no-deps --user root --entrypoint sh backend -c 'chown 10001 /app/backend/data/aerolink.db'
docker compose start backend
```

Ops sessions live in memory, so everyone logs in again after a restore. Pilot screens paired after the backup are gone.

### VM snapshots

The cron copy protects the database only. Also take regular VM snapshots (Proxmox, for example) and one before each upgrade. They cover `.env` (the pairing secret and the Ops password hashes), the Docker volumes and the host. Keep a separate copy of `.env`, because the demo QR codes change without `PAIRING_SECRET`.
