#include <Arduino.h>
#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <TinyGPSPlus.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <math.h>

#if __has_include("config.h")
#include "config.h"
#else
#warning                                                                       \
    "Using config.example.h -- copy to include/config.h with your Wi-Fi and device token!"
#include "config.example.h"
#endif

#include "root_ca.h"

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------
static constexpr size_t MAX_QUEUE_SIZE =
    100; // Backend accepts 1..100 records per batch
static constexpr int64_t MAX_RECORD_AGE_S =
    280; // Backend rejects >300 s; leave 20 s margin
static constexpr uint32_t WIFI_RETRY_INTERVAL_MS = 10000;
static constexpr uint32_t BACKOFF_MIN_MS = 1500;
static constexpr uint32_t BACKOFF_MAX_MS = 10000;
static constexpr uint32_t GNSS_NO_DATA_WARN_MS = 5000;

// ---------------------------------------------------------------------------
// Data types
// ---------------------------------------------------------------------------
struct TelemetryRecord {
  int64_t epoch_s;
  char timestamp[32]; // "YYYY-MM-DDTHH:MM:SSZ"
  double lat;
  double lon;
  bool has_alt;
  double alt_m;
  double heading_deg;
  double ground_speed_mps;
  bool has_vspeed;
  double vertical_speed_mps;
  char fix[5]; // "3d", "2d", "none"
  bool has_hdop;
  double hdop;
};

enum class UnitState {
  WIFI_CONNECTING,
  GNSS_SEARCHING,
  ONLINE_OK,
  BUFFERING,
  CONFIG_OR_VALIDATION_ERROR,
};

// ---------------------------------------------------------------------------
// Globals
// ---------------------------------------------------------------------------
static TinyGPSPlus gps;
// ATGM336H is GPS+BDS dual-mode and outputs $GNGSA (or $GPGSA). Term 2 is fix
// mode: 1=none, 2=2D, 3=3D.
static TinyGPSCustom gngsaFix(gps, "GNGSA", 2);
static TinyGPSCustom gpgsaFix(gps, "GPGSA", 2);

static WiFiClientSecure tlsClient;
static HTTPClient http;
static String telemetryUrl;
static String authHeader;

// Circular queue (oldest at qHead, count = qCount)
static TelemetryRecord queueBuf[MAX_QUEUE_SIZE];
static size_t qHead = 0;
static size_t qCount = 0;

// Sampling / vertical speed state
static int64_t lastSampleEpoch = 0;
static bool hasPrevAlt = false;
static double prevAltM = 0.0;
static int64_t prevAltEpoch = 0;

// Networking / retry state
static uint32_t lastWifiAttemptMs = 0;
static uint32_t lastPostAttemptMs = 0;
static uint32_t currentBackoffMs = BACKOFF_MIN_MS;
static bool lastPostOk = false;
static bool configOrValidationError = false;
static uint32_t lastUploadFlashUntilMs = 0;
static uint32_t lastStatusLogMs = 0;
static uint32_t lastGnssCharMs = 0;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
static double clampDouble(double v, double lo, double hi) {
  if (isnan(v) || isinf(v))
    return lo;
  if (v < lo)
    return lo;
  if (v > hi)
    return hi;
  return v;
}

static double normalizeHeading(double deg) {
  if (isnan(deg) || isinf(deg))
    return 0.0;
  double h = fmod(deg, 360.0);
  if (h < 0.0)
    h += 360.0;
  if (h >= 360.0)
    h = 0.0;
  return h;
}

// Pure UTC calendar to Unix epoch seconds (Howard Hinnant's algorithm, valid
// for all modern dates).
static int64_t utcToEpoch(int year, int month, int day, int hour, int minute,
                          int second) {
  int y = year - (month <= 2 ? 1 : 0);
  int era = (y >= 0 ? y : y - 399) / 400;
  unsigned yoe = static_cast<unsigned>(y - era * 400);
  unsigned doy = (153 * (month + (month > 2 ? -3 : 9)) + 2) / 5 +
                 static_cast<unsigned>(day) - 1;
  unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
  int64_t days =
      static_cast<int64_t>(era) * 146097 + static_cast<int64_t>(doe) - 719468;
  return days * 86400LL + hour * 3600LL + minute * 60LL + second;
}

static int currentFixMode() {
  if (gngsaFix.isValid() && gngsaFix.age() < 5000) {
    return atoi(gngsaFix.value());
  }
  if (gpgsaFix.isValid() && gpgsaFix.age() < 5000) {
    return atoi(gpgsaFix.value());
  }
  // Fallback if GSA has not arrived yet: infer 3D only if both location and
  // altitude are valid
  if (gps.location.isValid() && gps.altitude.isValid() &&
      gps.satellites.value() >= 4) {
    return 3;
  }
  return 1;
}

static const char *fixModeToString(int mode) {
  if (mode == 3)
    return "3d";
  if (mode == 2)
    return "2d";
  return "none";
}

// ---------------------------------------------------------------------------
// Ring Buffer
// ---------------------------------------------------------------------------
static void enqueueRecord(const TelemetryRecord &rec) {
  if (qCount == MAX_QUEUE_SIZE) {
    // Drop oldest to make room for newest
    qHead = (qHead + 1) % MAX_QUEUE_SIZE;
    qCount--;
  }
  size_t tail = (qHead + qCount) % MAX_QUEUE_SIZE;
  queueBuf[tail] = rec;
  qCount++;
}

static void dropOldest(size_t n) {
  if (n >= qCount) {
    qHead = 0;
    qCount = 0;
  } else {
    qHead = (qHead + n) % MAX_QUEUE_SIZE;
    qCount -= n;
  }
}

static void pruneStaleRecords(int64_t nowEpoch) {
  size_t dropped = 0;
  while (qCount > 0 &&
         (nowEpoch - queueBuf[qHead].epoch_s) > MAX_RECORD_AGE_S) {
    qHead = (qHead + 1) % MAX_QUEUE_SIZE;
    qCount--;
    dropped++;
  }
  if (dropped > 0) {
    Serial.printf("[QUEUE] Pruned %u stale record(s) (>%lld s old)\n",
                  static_cast<unsigned>(dropped),
                  static_cast<long long>(MAX_RECORD_AGE_S));
  }
}

// ---------------------------------------------------------------------------
// Status LED (Onboard WS2812 RGB LED — GPIO 48 on v1.0, GPIO 38 on v1.1/clones)
// ---------------------------------------------------------------------------
static void setRgbLed(uint8_t r, uint8_t g, uint8_t b) {
  static uint8_t lastR = 255, lastG = 255, lastB = 255;
  if (r == lastR && g == lastG && b == lastB)
    return;
  lastR = r;
  lastG = g;
  lastB = b;
  rgbLedWrite(48, r, g, b);
  rgbLedWrite(38, r, g, b);
}

static UnitState computeUnitState() {
  if (configOrValidationError)
    return UnitState::CONFIG_OR_VALIDATION_ERROR;
  if (WiFi.status() != WL_CONNECTED)
    return UnitState::WIFI_CONNECTING;

  bool has3dFix = gps.location.isValid() && gps.location.age() < 3000 &&
                  gps.date.isValid() && gps.time.isValid() &&
                  currentFixMode() == 3 &&
                  (!gps.hdop.isValid() || gps.hdop.hdop() <= MAX_HDOP_ACCEPTED);
  if (!has3dFix)
    return UnitState::GNSS_SEARCHING;
  if (lastPostOk && qCount == 0)
    return UnitState::ONLINE_OK;
  return UnitState::BUFFERING;
}

static void updateStatusLed() {
  uint32_t now = millis();
  UnitState st = computeUnitState();

  switch (st) {
  case UnitState::WIFI_CONNECTING: {
    // Blue fast blink (200 ms on/off)
    bool on = ((now / 200) % 2) == 0;
    setRgbLed(0, 0, on ? 40 : 0);
    break;
  }

  case UnitState::GNSS_SEARCHING: {
    // Yellow/Amber blink (500 ms on / 500 ms off): Wi-Fi up, waiting for 3D fix
    bool on = ((now / 500) % 2) == 0;
    setRgbLed(on ? 35 : 0, on ? 22 : 0, 0);
    break;
  }

  case UnitState::ONLINE_OK: {
    // Solid Green, briefly brighter on each 202 upload
    bool flash = (now < lastUploadFlashUntilMs);
    setRgbLed(0, flash ? 80 : 25, 0);
    break;
  }

  case UnitState::BUFFERING: {
    // Cyan slow blink (1000 ms on/off): 3D fix locked, buffering locally
    bool on = ((now / 1000) % 2) == 0;
    setRgbLed(0, on ? 30 : 0, on ? 30 : 0);
    break;
  }

  case UnitState::CONFIG_OR_VALIDATION_ERROR: {
    // Red fast blink (250 ms on/off): 401/403 auth or 422 geofence/validation error
    bool on = ((now / 250) % 2) == 0;
    setRgbLed(on ? 50 : 0, 0, 0);
    break;
  }
  }
}

// ---------------------------------------------------------------------------
// Wi-Fi Management
// ---------------------------------------------------------------------------
static void logNearbyNetworks() {
  Serial.println("[WIFI] Scanning visible 2.4 GHz networks...");
  int n = WiFi.scanNetworks(false, false, false, 300);
  if (n <= 0) {
    Serial.println("[WIFI] No 2.4 GHz networks found.");
  } else {
    for (int i = 0; i < n && i < 12; ++i) {
      String ssid = WiFi.SSID(i);
      bool hasCurly = ssid.indexOf("\xE2\x80\x99") >= 0;
      Serial.printf("[WIFI]   %2d) \"%s\" (RSSI=%ld ch=%ld%s)\n", i + 1,
                    ssid.c_str(), static_cast<long>(WiFi.RSSI(i)),
                    static_cast<long>(WiFi.channel(i)),
                    hasCurly ? "  <-- NOTE: curly apostrophe!" : "");
    }
  }
  WiFi.scanDelete();
}

static void startWifiConnect() {
  WiFi.disconnect(false);
  delay(50);
  Serial.printf("[WIFI] Connecting to \"%s\"...\n", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.setSleep(
      false); // Keep low latency for 1 Hz HTTPS posts over phone hotspot
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  lastWifiAttemptMs = millis();
}

static void maintainWifi() {
  static bool wasConnected = false;
  static uint8_t retryCount = 0;
  bool connected = (WiFi.status() == WL_CONNECTED);

  if (connected && !wasConnected) {
    wasConnected = true;
    retryCount = 0;
    Serial.printf("[WIFI] Connected! IP=%s RSSI=%d dBm\n",
                  WiFi.localIP().toString().c_str(), WiFi.RSSI());
    currentBackoffMs = BACKOFF_MIN_MS;
  } else if (!connected && wasConnected) {
    wasConnected = false;
    lastPostOk = false;
    Serial.println("[WIFI] Disconnected; buffering fixes locally.");
  }

  if (!connected && (millis() - lastWifiAttemptMs) >= WIFI_RETRY_INTERVAL_MS) {
    retryCount++;
    if (retryCount == 1 || (retryCount % 3) == 0) {
      WiFi.disconnect(false);
      logNearbyNetworks();
    }
    startWifiConnect();
  }
}

// ---------------------------------------------------------------------------
// GNSS Sampling (1 Hz)
// ---------------------------------------------------------------------------
static void pollGnss() {
  while (Serial1.available() > 0) {
    char c = static_cast<char>(Serial1.read());
    gps.encode(c);
    lastGnssCharMs = millis();
  }

  if (!gps.location.isUpdated()) {
    return;
  }

  if (!gps.location.isValid() || !gps.date.isValid() || !gps.time.isValid()) {
    return;
  }

  // Require a valid modern UTC year from GNSS (ignores 2000-00-00 pre-lock
  // defaults)
  int year = gps.date.year();
  if (year < 2024 || year > 2099) {
    return;
  }

  int64_t epoch =
      utcToEpoch(year, gps.date.month(), gps.date.day(), gps.time.hour(),
                 gps.time.minute(), gps.time.second());

  // Enforce strictly increasing timestamps (backend drops duplicates &
  // out-of-order)
  if (epoch <= lastSampleEpoch) {
    return;
  }

  int fixMode = currentFixMode();
  double hdop = gps.hdop.isValid() ? gps.hdop.hdop() : 99.9;

  // Only enqueue 3D fixes with HDOP <= 5.0 (backend drops anything else as
  // poor_fix)
  if (fixMode != 3 || hdop > MAX_HDOP_ACCEPTED) {
    return;
  }

  lastSampleEpoch = epoch;

  TelemetryRecord rec{};
  rec.epoch_s = epoch;
  snprintf(rec.timestamp, sizeof(rec.timestamp),
           "%04d-%02d-%02dT%02d:%02d:%02dZ", year, gps.date.month(),
           gps.date.day(), gps.time.hour(), gps.time.minute(),
           gps.time.second());

  rec.lat = gps.location.lat();
  rec.lon = gps.location.lng();
  rec.heading_deg =
      gps.course.isValid() ? normalizeHeading(gps.course.deg()) : 0.0;
  rec.ground_speed_mps =
      gps.speed.isValid() ? clampDouble(gps.speed.mps(), 0.0, 150.0) : 0.0;

  if (gps.altitude.isValid()) {
    rec.has_alt = true;
    rec.alt_m = clampDouble(gps.altitude.meters(), -100.0, 10000.0);

    if (hasPrevAlt) {
      int64_t dt = epoch - prevAltEpoch;
      if (dt >= 1 && dt <= 5) {
        rec.has_vspeed = true;
        rec.vertical_speed_mps = clampDouble(
            (rec.alt_m - prevAltM) / static_cast<double>(dt), -50.0, 50.0);
      }
    }
    hasPrevAlt = true;
    prevAltM = rec.alt_m;
    prevAltEpoch = epoch;
  }

  strncpy(rec.fix, fixModeToString(fixMode), sizeof(rec.fix) - 1);
  rec.has_hdop = gps.hdop.isValid();
  rec.hdop = hdop;

  enqueueRecord(rec);
  pruneStaleRecords(epoch);
}

// ---------------------------------------------------------------------------
// HTTPS Telemetry Upload
// ---------------------------------------------------------------------------
static void writeRecordJson(JsonObject obj, const TelemetryRecord &r) {
  obj["schema_version"] = "5.0";
  obj["aircraft_id"] = AIRCRAFT_ID;
  obj["timestamp"] = r.timestamp;
  obj["lat"] = r.lat;
  obj["lon"] = r.lon;
  if (r.has_alt) {
    obj["alt_m"] = r.alt_m;
  }
  obj["heading_deg"] = r.heading_deg;
  obj["ground_speed_mps"] = r.ground_speed_mps;
  if (r.has_vspeed) {
    obj["vertical_speed_mps"] = r.vertical_speed_mps;
  }
  obj["fix"] = r.fix;
  if (r.has_hdop) {
    obj["hdop"] = r.hdop;
  }
}

static void flushQueue() {
  if (qCount == 0 || WiFi.status() != WL_CONNECTED) {
    return;
  }

  uint32_t now = millis();
  uint32_t minWait = lastPostOk ? SEND_INTERVAL_MS : currentBackoffMs;
  if ((now - lastPostAttemptMs) < minWait) {
    return;
  }

  if (lastSampleEpoch > 0) {
    pruneStaleRecords(lastSampleEpoch);
  }
  if (qCount == 0) {
    return;
  }

  lastPostAttemptMs = now;
  size_t batchCount = qCount; // qCount <= MAX_QUEUE_SIZE (100)

  JsonDocument doc;
  if (batchCount == 1) {
    writeRecordJson(doc.to<JsonObject>(), queueBuf[qHead]);
  } else {
    JsonArray arr = doc.to<JsonArray>();
    for (size_t i = 0; i < batchCount; ++i) {
      size_t idx = (qHead + i) % MAX_QUEUE_SIZE;
      writeRecordJson(arr.add<JsonObject>(), queueBuf[idx]);
    }
  }

  String body;
  serializeJson(doc, body);

  http.setTimeout(HTTP_TIMEOUT_MS);
  http.setReuse(true);
  if (!http.begin(tlsClient, telemetryUrl)) {
    Serial.println("[HTTP] Failed to initialize TLS connection");
    lastPostOk = false;
    currentBackoffMs = min(currentBackoffMs * 2, BACKOFF_MAX_MS);
    return;
  }

  http.addHeader("Content-Type", "application/json");
  http.addHeader("Authorization", authHeader);

  int code = http.POST(body);
  String resp = (code > 0) ? http.getString() : "";

  if (code == 202) {
    dropOldest(batchCount);
    lastPostOk = true;
    configOrValidationError = false;
    currentBackoffMs = BACKOFF_MIN_MS;
    lastUploadFlashUntilMs = millis() + 60;
    Serial.printf("[HTTP] 202 OK (sent=%u) %s\n",
                  static_cast<unsigned>(batchCount), resp.c_str());
  } else if (code == 401 || code == 403) {
    lastPostOk = false;
    configOrValidationError = true;
    currentBackoffMs = BACKOFF_MAX_MS;
    Serial.printf(
        "[HTTP] %d AUTH ERROR — check DEVICE_TOKEN and AIRCRAFT_ID: %s\n", code,
        resp.c_str());
  } else if (code == 422) {
    // Validation or geofence error (e.g., outside Central Florida bbox or clock
    // skew). Drop the rejected batch so the queue doesn't jam indefinitely.
    dropOldest(batchCount);
    lastPostOk = false;
    configOrValidationError = true;
    currentBackoffMs = BACKOFF_MAX_MS;
    Serial.printf("[HTTP] 422 REJECTED (dropped=%u): %s\n",
                  static_cast<unsigned>(batchCount), resp.c_str());
  } else {
    // Transient network / TLS / 5xx error: keep records in queue and back off
    lastPostOk = false;
    currentBackoffMs = min(currentBackoffMs * 2, BACKOFF_MAX_MS);
    Serial.printf("[HTTP] Error %d (%s) — queued=%u, retrying in %lu ms\n",
                  code, http.errorToString(code).c_str(),
                  static_cast<unsigned>(qCount),
                  static_cast<unsigned long>(currentBackoffMs));
    http.end();
  }
}

// ---------------------------------------------------------------------------
// Periodic Serial Diagnostics
// ---------------------------------------------------------------------------
static void logPeriodicStatus() {
  uint32_t now = millis();
  if ((now - lastStatusLogMs) < 5000) {
    return;
  }
  lastStatusLogMs = now;

  if (now - lastGnssCharMs > GNSS_NO_DATA_WARN_MS) {
    Serial.println("[GNSS] WARNING: No NMEA bytes received! Check ATGM336H "
                   "wiring (TXD->GPIO18, RXD->GPIO17, 3V3, GND).");
    return;
  }

  Serial.printf("[STATUS] wifi=%s rssi=%d sats=%lu fix=%s hdop=%.2f lat=%.5f "
                "lon=%.5f alt=%.1fm spd=%.1fm/s q=%u\n",
                WiFi.status() == WL_CONNECTED ? "up" : "down",
                WiFi.status() == WL_CONNECTED ? WiFi.RSSI() : 0,
                gps.satellites.isValid() ? gps.satellites.value() : 0UL,
                fixModeToString(currentFixMode()),
                gps.hdop.isValid() ? gps.hdop.hdop() : 99.9,
                gps.location.isValid() ? gps.location.lat() : 0.0,
                gps.location.isValid() ? gps.location.lng() : 0.0,
                gps.altitude.isValid() ? gps.altitude.meters() : 0.0,
                gps.speed.isValid() ? gps.speed.mps() : 0.0,
                static_cast<unsigned>(qCount));
}

// ---------------------------------------------------------------------------
// Arduino Entrypoints
// ---------------------------------------------------------------------------
void setup() {
  Serial.begin(115200);
  delay(300);
  Serial.println();
  Serial.println("===========================================");
  Serial.println(" AeroLink ESP32-S3 GNSS Telemetry Unit");
  Serial.println("===========================================");
  Serial.printf(" Unit ID : %s\n", AIRCRAFT_ID);
  Serial.printf(" Server  : %s/api/telemetry\n", AEROLINK_HOST);
  Serial.printf(" GNSS    : Serial1 RX=GPIO%d TX=GPIO%d @ %d baud\n",
                GNSS_RX_PIN, GNSS_TX_PIN, GNSS_BAUD);
  Serial.println(" LED     : Onboard RGB (GPIO48/GPIO38)");
  Serial.println("===========================================");

  // Brief white power-on flash on the onboard RGB LED
  setRgbLed(30, 30, 30);
  delay(250);
  setRgbLed(0, 0, 0);

  // Quick 1.5 s electrical activity scan across safe GPIOs before starting Serial1
  static const int scanPins[] = {1,  2,  4,  5,  6,  7,  8,  9,  10, 11, 12,
                                 13, 14, 15, 16, 17, 18, 21, 39, 40, 41, 42,
                                 43, 44, 47};
  constexpr size_t nPins = sizeof(scanPins) / sizeof(scanPins[0]);
  uint32_t edges[nPins] = {};
  int lastVal[nPins] = {};
  for (size_t i = 0; i < nPins; ++i) {
    pinMode(scanPins[i], INPUT_PULLDOWN);
    lastVal[i] = digitalRead(scanPins[i]);
  }
  uint32_t tEnd = millis() + 1500;
  while (millis() < tEnd) {
    for (size_t i = 0; i < nPins; ++i) {
      int v = digitalRead(scanPins[i]);
      if (v != lastVal[i]) {
        edges[i]++;
        lastVal[i] = v;
      }
    }
  }
  int rxPin = GNSS_RX_PIN;
  int txPin = GNSS_TX_PIN;
  uint32_t rxEdges = 0, txEdges = 0;
  Serial.print("[GNSS-SCAN] Active/HIGH pins:");
  bool anyActive = false;
  for (size_t i = 0; i < nPins; ++i) {
    if (scanPins[i] == rxPin) rxEdges = edges[i];
    if (scanPins[i] == txPin) txEdges = edges[i];
    if (edges[i] > 0 || lastVal[i] == HIGH) {
      Serial.printf(" GPIO%d(edges=%lu,val=%d)", scanPins[i],
                    static_cast<unsigned long>(edges[i]), lastVal[i]);
      anyActive = true;
    }
  }
  if (!anyActive)
    Serial.print(" NONE (check TX jumper wire continuity to ESP32)");
  Serial.println();

  if (rxEdges == 0 && txEdges > 10) {
    Serial.printf("[GNSS-SCAN] Auto-swapping UART pins: using RX=GPIO%d TX=GPIO%d\n",
                  txPin, rxPin);
    int tmp = rxPin;
    rxPin = txPin;
    txPin = tmp;
  }

  Serial1.begin(GNSS_BAUD, SERIAL_8N1, rxPin, txPin);
  lastGnssCharMs = millis();

  telemetryUrl = String(AEROLINK_HOST) + "/api/telemetry";
  authHeader = String("Bearer ") + DEVICE_TOKEN;

  tlsClient.setCACert(AEROLINK_ROOT_CA);

  startWifiConnect();
}

void loop() {
  pollGnss();
  maintainWifi();
  flushQueue();
  updateStatusLed();
  logPeriodicStatus();
}
