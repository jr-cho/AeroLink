# Real low-altitude flights over Central Florida (adsb.lol)

Contains data from [adsb.lol](https://www.adsb.lol/docs/open-data/historical/), licensed under the
[Open Database License (ODbL 1.0)](https://opendatacommons.org/licenses/odbl/1-0/).

This folder is a **derived database** of helicopter and light-aircraft flight segments. The segments cover the Central Florida
focus region (lat 27.3 to 28.8, lon −82.8 to −81.1). Altitude runs 100 to 3,000 ft and speed 40 to 160 kt.
They use ADS-B positions only, exclude military and airline traffic, and are resampled to 1 Hz.
As the ODbL requires, the folder carries the same license (share-alike).

**Identifiers are pseudonymized.** The files carry no registrations. `icao` and `callsign` are stable pseudonyms
(`AC0001…`, `CS0001…`). An aircraft has the same pseudonym in every file of this folder.
The rewrite also changes `segment_id`, which starts with the ICAO address. Nobody keeps the mapping from pseudonym to real identifier, so the
files cannot be traced back to an aircraft or an owner from this repository. The rewrite preserves the order of
segment ids, so benchmark results do not change.

- `segments-YYYY-MM-DD.parquet`: one row per second per segment. Columns: `day`, `segment_id`,
  `icao` (pseudonym), `type_code`, `category`, `callsign` (pseudonym), `t` (unix s), `lat`, `lon`,
  `alt_ft`, `gs_kt`, `track_deg`, `vrate_fpm`.
- `report-YYYY-MM-DD.json`: how many aircraft and points each filter removed that day.

Rebuild from the source with (from `backend/`):

    uv run python -m aerolink.realdata.fetch --days 14

`fetch` writes new days already pseudonymized. Each day file gets its own random key, which nobody stores.
An aircraft's pseudonym therefore differs from one day to the next. Nobody can link it across days or to the public registry.

To pseudonymize files that still carry real identifiers (for example an older copy), run the following command once
over the complete folder (from `backend/`):

    uv run python -m aerolink.realdata.pseudonymize --data data/adsblol

It rewrites every `segments-*.parquet` in the folder and refuses files that are already pseudonymized, so it cannot
mix two mappings. The command holds the mapping in memory only and discards it.

Filters: `aerolink.realdata.config.FilterConfig`. The folder does not store the raw daily dumps. The command above streams them from adsb.lol's GitHub releases.
