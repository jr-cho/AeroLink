# AeroLink ESP32-S3 GNSS Telemetry Unit

PlatformIO (Arduino) firmware and KiCad schematic for the physical AeroLink telemetry unit:
- **MCU:** ESP32-S3-DEV-KIT (N8R2 / N8R8 / N16R8 compatible)
- **GNSS:** Teyleten Robot ATGM336H GPS+BDS Dual-Mode Module (9600 baud NMEA)
- **Status Indicator:** External single Red LED + 220 Ω current-limiting resistor
- **Backend:** `POST https://aerolink.jr-cho.com/api/telemetry` (AeroLink v5.0 contract)

## Hardware Wiring

Open `firmware/hardware/aerolink-unit.kicad_sch` in KiCad to view the full schematic.

| ESP32-S3 Pin | Connects To | Notes |
|---|---|---|
| `3V3` | ATGM336H `VCC` | 3.3 V power from ESP32-S3 onboard regulator |
| `GND` | ATGM336H `GND` & LED Cathode (`-`) | Common ground |
| `GPIO 17` (`TX1`) | ATGM336H `RXD` | UART1 TX -> GNSS RX (crossed) |
| `GPIO 18` (`RX1`) | ATGM336H `TXD` | UART1 RX <- GNSS TX (crossed) |
| `GPIO 4` | `220 Ω` resistor -> Red LED Anode (`+`) | Longer LED leg to resistor; shorter/flat-side leg to `GND` |
| *(unconnected)* | ATGM336H `PPS` | Not needed |

> **Why these pins?** `GPIO 4`, `GPIO 17`, and `GPIO 18` avoid ESP32-S3 strapping pins (`0, 3, 45, 46`), USB (`19, 20`), UART0 (`43, 44`), and Octal Flash/PSRAM pins (`26–37`) used on `N8R8`/`N16R8` devkits.

## Status LED Legend (Red LED on GPIO 4)

| Pattern | Meaning |
|---|---|
| **Fast blink** (150 ms on/off) | Connecting to phone Wi-Fi hotspot |
| **Double-blink** every 2 s | Wi-Fi connected, waiting for 3D GNSS fix (`HDOP <= 5.0`) |
| **Solid ON** (brief 60 ms dip per upload) | Healthy — 3D GNSS lock & backend accepting telemetry (`202 OK`) |
| **Slow blink** (1 s on / 1 s off) | 3D GNSS lock, buffering fixes locally (Wi-Fi/server unreachable) |
| **Triple-blink** every 2 s | Auth error (`401`/`403`) or validation/geofence error (`422`) — check Serial Monitor |

## Setup & Flashing

1. **Provision the unit on your AeroLink server** (if not already done):
   ```sh
   docker compose exec backend python -m aerolink.service.devices provision unit-01 --callsign N123AL
   ```
   Save the printed **device token** (shown once) and copy the QR label (`labels/unit-01.png` / `.svg`) for pairing a pilot phone.

2. **Create your local config file** (`config.h` is git-ignored):
   ```sh
   cp firmware/include/config.example.h firmware/include/config.h
   ```
   Edit `firmware/include/config.h` and set:
   - `WIFI_SSID` / `WIFI_PASSWORD` (your phone's hotspot — use 2.4 GHz / "Maximize Compatibility" on iPhone)
   - `AIRCRAFT_ID` (e.g., `"unit-01"`)
   - `DEVICE_TOKEN` (from step 1)

3. **Build, flash, and monitor with PlatformIO:**
   ```sh
   cd firmware
   pio run -t upload
   pio device monitor
   ```

## Notes & Troubleshooting

- **iPhone Hotspot:** Enable **Maximize Compatibility** in Personal Hotspot settings so the phone broadcasts 2.4 GHz Wi-Fi (ESP32-S3 only supports 2.4 GHz).
- **TLS Certificates:** `firmware/include/root_ca.h` bundles **GTS Root R4** (Google Trust Services / Cloudflare SSL used by `aerolink.jr-cho.com`) and **ISRG Root X1** (Let's Encrypt fallback).
- **Central Florida Geofence (`422`):** The backend rejects telemetry outside the Central Florida corridor bounding box (`lat 27.3600–28.7565`, `lon -82.5613 to -81.1781`). If you see `422` in the Serial Monitor while testing outside Central Florida, that's expected.
- **No GNSS bytes warning:** Double-check that `ATGM336H TXD` goes to `GPIO 18` and `ATGM336H RXD` goes to `GPIO 17`, and move near a window or outdoors for the first cold lock (usually 30–60 s).
- **Wi-Fi dropouts:** Up to 100 fixes (~100 s at 1 Hz) are buffered in RAM and flushed oldest-first in a single batch once reconnected. Records older than 280 s are automatically pruned before sending so a stale timestamp never causes a batch `422`.
