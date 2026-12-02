# AeroLink container images

CI (`.github/workflows/images.yml`) builds two AeroLink images for `linux/amd64` and pushes them to GitHub Container
Registry (GHCR); it also pushes to Google Artifact Registry when the five `GCP_*` / `GAR_REPOSITORY` repository variables
named in the workflow header are set. `compose.yaml` runs both. The backend image is about 1.3 GB (mostly the Python
scientific libraries).

| Image | What it is for |
|---|---|
| `ghcr.io/jr-cho/aerolink-backend` | The AeroLink server: API, WebSockets, forecasts (LightGBM), route engine, QR pairing, Ops login, and the in-process simulator. SQLite is its database. |
| `ghcr.io/jr-cho/aerolink-caddy` | The web front door: serves the React app (baked in), proxies `/api` and `/ws` to the backend, and does TLS. It has no login of its own: the backend checks Ops and pilot sessions. |

## Getting the images
- **From main:** every push to `main` builds and pushes images tagged `<commit sha>` and `main`.
- **From any branch** (only once this workflow file is on `main`; GitHub only offers manual runs for workflows on
  the default branch): on GitHub, open Actions, then Images, then **Run workflow**, and pick the branch. The run
  pushes images tagged `<commit sha>` and `<branch name>`; for example, the m6 branch gives
  `m6-live-system-and-web`.
- Pull requests only build to check the images; they don't push.

On the server:
```sh
docker login ghcr.io -u jr-cho        # only needed if the packages are private: use a token with read:packages
IMAGE_REGISTRY=ghcr.io/jr-cho IMAGE_TAG=<tag> docker compose pull
IMAGE_REGISTRY=ghcr.io/jr-cho IMAGE_TAG=<tag> docker compose up -d
```

## What the server needs next to the images
Copy these from the repo. None of them is baked into an image:
- `compose.yaml`;
- `.env`, made by `scripts/dev-setup.sh` (it generates `PAIRING_SECRET` and asks for the Admin and Judge passwords,
  storing only their hashes). It holds secrets, so never commit it. Set `AEROLINK_ENV_FILE=<path>` to make compose
  read another file instead (for tests);
- `basemap/`, the map tiles (`scripts/basemap.sh`, downloaded once).

## Each service

**backend** (`aerolink-backend`)
- Settings come from `.env` (see `.env.example`: one line of comment per variable).
- On start it runs the database migration and loads the models. The data (SQLite) lives in the `aerolink-data` volume.
- It listens on 8000, on the host's loopback only. Public traffic goes through Caddy.
- Health check: `GET /healthz`. `GET /readyz` also says which Ops users can log in.
- The simulator runs inside this process (`SIM_ENABLED`, `SIM_SCENARIO`).

**caddy** (`aerolink-caddy`)
- Serves the web app and forwards `/api`, `/ws`, `/healthz` and `/readyz` to the backend. No basic auth.
- **Behind `tailscale serve`** (`scripts/phone-https.sh`): set `AEROLINK_DOMAIN=:80` so Caddy serves plain HTTP. Set
  `AEROLINK_SITE=https://<your tailnet host>` so pairing QR codes point at the public address, and keep
  `AEROLINK_COOKIE_SECURE=1` (the browser sees HTTPS).
- With a real domain in `AEROLINK_DOMAIN`, Caddy gets a Let's Encrypt certificate itself on 80/443.
- `HTTP_PORT` and `HTTPS_PORT` change the host ports when 80 or 443 is taken.

## Notes
- Images are `linux/amd64` only. An ARM server (for example, a Raspberry Pi) needs an arm64 build. Ask, and it can
  be added to CI.
- Never expose port 8000 to the internet. Only Caddy faces out.
- Back up the data as described in [DEPLOY.md](DEPLOY.md#backups): the backend image has no `sqlite3` program, so the backup uses Python's `sqlite3` module inside it.
