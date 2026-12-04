#pragma once

// Copy this file to `firmware/include/config.h` and fill in your credentials.
// `config.h` is git-ignored so your Wi-Fi password and device token stay local.

// ---------------------------------------------------------------------------
// Wi-Fi (phone hotspot)
// ---------------------------------------------------------------------------
#define WIFI_SSID       "YOUR_HOTSPOT_SSID"
#define WIFI_PASSWORD   "YOUR_HOTSPOT_PASSWORD"

// ---------------------------------------------------------------------------
// AeroLink Backend & Provisioned Unit Credentials
// Provision a unit on the server with:
//   docker compose exec backend python -m aerolink.service.devices provision unit-01 --callsign N123AL
// ---------------------------------------------------------------------------
#define AEROLINK_HOST   "https://aerolink.jr-cho.com"
#define AIRCRAFT_ID     "unit-01"
#define DEVICE_TOKEN    "PASTE_DEVICE_TOKEN_HERE"

// ---------------------------------------------------------------------------
// Hardware Pins (matches firmware/hardware/aerolink-unit.kicad_sch)
// Avoids ESP32-S3 strapping pins (0, 3, 45, 46), USB (19, 20), and
// Octal Flash/PSRAM pins (26-37) so it works on N8R8 / N16R8 devkits.
// ---------------------------------------------------------------------------
#define GNSS_RX_PIN     18      // ESP32-S3 GPIO18  <--  ATGM336H TXD
#define GNSS_TX_PIN     17      // ESP32-S3 GPIO17  -->  ATGM336H RXD
#define GNSS_BAUD       9600    // ATGM336H default NMEA baud rate

#define STATUS_LED_PIN  4       // ESP32-S3 GPIO4   -->  220 ohm --> Red LED (+) --> GND

// ---------------------------------------------------------------------------
// Telemetry & Timing
// ---------------------------------------------------------------------------
#define SEND_INTERVAL_MS    1000    // Target 1 Hz telemetry rate
#define MAX_HDOP_ACCEPTED   5.0f    // Backend drops records with hdop > 5.0
#define HTTP_TIMEOUT_MS     8000    // HTTPS POST timeout
