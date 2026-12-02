# AeroLink

AeroLink is a prototype that predicts air traffic and suggests routes for eVTOL air taxis. The simulated low-altitude corridors follow FDOT's Aerial Highway Network between Tampa, Lakeland, Orlando and Sebring in Central Florida. Future eVTOL pilots get route options, ETA windows, a predicted-congestion view and in-flight "faster route" offers on a phone paired by QR code. Operations staff watch live and predicted traffic on a dashboard.

A LightGBM model predicts arrival times, and MAPIE conformal prediction puts a calibrated p10 to p90 window around each ETA. Plain code then ranks the routes by predicted travel time plus a congestion penalty, and no LLM is involved. Claude Code built the project: Claude Opus coordinated the work and Claude Sonnet and Haiku subagents wrote the code.

**Prototype. Advisory only. Not certified, not for flight, not ATC, and not affiliated with the FAA or FDOT.** AeroLink never controls a flight.

**Judge access.** Open the site, choose **Ops**, and log in as `Judge`. The team gives the password in person and never stores it in this repository. Each demo aircraft on `/ops` shows a QR code that pairs a phone.

## Quick setup on a server

Use a Linux server with ports 80 and 443 open to the internet and a domain name that points at it.

1. Install Docker Engine with Compose v2, `git`, `openssl`, `python3`, `curl`, `tar` and [`pmtiles`](https://docs.protomaps.com/pmtiles/cli).
2. Clone the repository and enter it.

   ```bash
   git clone git@github.com:jr-cho/AeroLink.git
   cd AeroLink
   ```

3. Create `.env`. The script asks twice for the `Admin` and `Judge` passwords with hidden input and writes only their hashes.

   ```bash
   scripts/dev-setup.sh --domain <your-domain>
   ```

   If `uv` is not installed, run `docker compose build backend` first. The script then hashes the passwords inside the backend image.

4. Download the Florida basemap once. It takes about 475 MB.

   ```bash
   scripts/basemap.sh
   ```

5. Start the backend and Caddy.

   ```bash
   docker compose up -d --build
   docker compose ps
   ```

6. Make sure the server answers. The output must contain `"ready": true` and `"forecaster": "aerolink-gbm"`.

   ```bash
   curl -s https://<your-domain>/readyz
   ```

7. Open `https://<your-domain>`, choose **Ops**, and log in as `Judge` or `Admin`.

To run on a laptop, skip `--domain` and open `https://localhost`. To pull CI-built images, back up the database or test on a real phone, follow [docs/DEPLOY.md](docs/DEPLOY.md).

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components, data flow, API, model, route engine, results and limitations.
- [docs/DEPLOY.md](docs/DEPLOY.md): server runbook, container images, phone test and backups.
- [contracts/README.md](contracts/README.md): message contracts and the physical unit's telemetry request.
- [backend/eval-results/README.md](backend/eval-results/README.md): committed evaluation results and the commands that reproduce them.
- [LICENSE](LICENSE): MIT license for the code.
