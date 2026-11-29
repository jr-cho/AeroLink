# AeroLink container images

CI (`.github/workflows/images.yml`) builds two AeroLink images for `linux/amd64` and pushes them to GitHub Container
Registry (GHCR). The stack also uses two official images. `compose.yaml` wires all four together.

| Image | What it is for |
|---|---|
| `ghcr.io/jr-cho/aerolink-backend` | The AeroLink server: API, WebSockets, MQTT client, forecasts (LightGBM, Chronos), reroutes, AI wording. The same image runs the **simulator** with a different command. |
| `ghcr.io/jr-cho/aerolink-caddy` | The web front door: serves the pilot screen, the Ops dashboard and the web map (baked in), proxies `/api` and `/ws` to the backend, and applies the dashboard login. |
| `eclipse-mosquitto:2` (official) | The MQTT broker the ESP32 units and the simulator talk to. |
| `postgres:16` (official) | The database. |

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
- `.env`, made by `scripts/dev-setup.sh` (it generates the passwords, the MQTT CA and accounts, and the dashboard
  login). It holds secrets, so never commit it;
- `mosquitto/` (`mosquitto.conf`, `acl`, `passwd`, `certs/`);
- `basemap/`, the map tiles (`scripts/basemap.sh`, downloaded once).

## Each service

**backend** (`aerolink-backend`)
- Settings come from `.env`: database, MQTT accounts, ADS-B and LLM.
- On start it runs the database migrations and loads the models. The first start downloads the Chronos weights into
  the `model-cache` volume.
- It listens on 8000, on the host's loopback only. Public traffic goes through Caddy.
- Health check: `GET /healthz`.
- **LLM:** set `LLM_BASE_URL` to your **private** Ollama address (reachable from the container, never public),
  `LLM_MODEL` to your model, and `LLM_API_KEY` to any non-empty value. If the LLM can't be reached, the AI wording
  falls back to a template.

**sim** (`aerolink-backend`, command `python -m aerolink.sim.live --loop --scenario …`)
- The simulated fleet. Its pilots follow AeroLink's rules: they acknowledge the disclaimer, answer reroutes, and fly
  the ones they accept.
- Pick the scenario with `SIM_SCENARIO`. It starts after the backend is healthy.

**caddy** (`aerolink-caddy`)
- Serves the web app and the dashboard login (`DASHBOARD_USER`, `DASHBOARD_PASSWORD_HASH`).
- `/device` and `/api/ai` are public; everything else on Ops needs the login.
- **Behind Cloudflare Tunnel:** set `AEROLINK_DOMAIN=:80` so Caddy serves plain HTTP. Cloudflare handles HTTPS.
  Point the tunnel's hostname at `http://<server>:80`. Set `AEROLINK_SITE=https://<your hostname>` so pairing QR codes
  point at the public address, and keep `AEROLINK_COOKIE_SECURE=1` (the browser sees HTTPS).
- Without a tunnel, set `AEROLINK_DOMAIN` to your domain, and Caddy gets a certificate itself on 80/443.

**mosquitto** (`eclipse-mosquitto:2`)
- Port 8883 is MQTT over TLS for devices. 1883 is internal only.
- Accounts are in `mosquitto/passwd` and topic rules in `mosquitto/acl`. Add a unit with `mosquitto/add-device.sh`.
- **Through Cloudflare Tunnel:** raw MQTT on 8883 doesn't pass through a tunnel to an ESP32. Devices will need MQTT
  over secure WebSockets (on 443), which is not set up yet (planned). Until then, devices need a direct path to 8883,
  or a broker on the same network, such as a laptop on the demo hotspot.

**postgres** (`postgres:16`)
- Data lives in the `pgdata` volume. Back it up; for example, snapshot the volume or run `pg_dump`.

## Notes
- Images are `linux/amd64` only. An ARM server (for example, a Raspberry Pi) needs an arm64 build. Ask, and it can
  be added to CI.
- Never expose Ollama, Postgres or port 8000 to the internet. Only Caddy (and MQTT for devices) face out.
- `AEROLINK_TEST_HOOKS=1` adds `POST /api/ops/test/propose-reroute/{flight_id}` (operator login required; the proposal is marked `trigger: test`). It is for automated tests only: never set it in a demo or in production, and never put it in `compose.yaml` or `.env`.
