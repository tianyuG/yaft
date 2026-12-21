/*
 * yaft screen for the Inkplate 10.
 *
 * yaft (on a Pi or any always-on computer) draws the frames; this sketch only
 * fetches and shows them:
 *   - every POLL_MS it reads YAFT_URL/frame.json (a few bytes);
 *   - when "id" changes it downloads YAFT_URL/frame.bin and draws it;
 *   - "full": false  -> fast partial update (black-and-white mode only),
 *     "full": true   -> full refresh, which also clears ghosting.
 *
 * Formats (see src/yaft/display/http.py):
 *   "bw1"   1 bit per pixel, rows padded to whole bytes, MSB first, 1 = black
 *   "grey3" 4 bits per pixel, high nibble first, 0 = black ... 7 = white
 *
 * Touch pads (the original e-radionica Inkplate 10 only) send commands to yaft:
 *   pad 1 = previous aerodrome, pad 2 = redraw now, pad 3 = next aerodrome.
 *   During quiet hours yaft shows "Quiet hour: press a key to wake up" and
 *   sets "quiet": true in frame.json; any pad then wakes yaft, and this sketch
 *   polls only every QUIET_POLL_MS meanwhile.
 * Swap the PAD_* defines below if yours are labelled the other way round.
 *
 * Build with the Soldered Inkplate Arduino library and board package; pick the
 * board entry that matches your Inkplate 10 revision. Copy secrets.example.h
 * to secrets.h first. Tested against InkplateLibrary 11.2.3 with Inkplate Boards
 * 4.0.0; the touch pad code also builds with the 10.x library (readTouchpad).
 */

#include "Inkplate.h"
#include <HTTPClient.h>
#include <WiFi.h>

#include "secrets.h"

static const uint32_t POLL_MS = 5000;           // how often to ask for a new frame
static const int MAX_PARTIALS = 30;             // force a full refresh after this many partial updates
static const uint32_t WIFI_TIMEOUT_MS = 30000;
static const uint32_t FAST_POLL_MS = 500;       // poll quickly for a while after a touch
static const uint32_t FAST_POLL_FOR_MS = 15000;
static const uint32_t QUIET_POLL_MS = 60000;    // while yaft sleeps through quiet hours

// Pad numbers, counted left to right.
#define PAD_PREVIOUS 1
#define PAD_REFRESH 2
#define PAD_NEXT 3

Inkplate display(INKPLATE_1BIT);

long lastId = -1;
bool yaftQuiet = false;
int partialsSinceFull = 0;
uint8_t *frameBuf = nullptr;
size_t frameCap = 0;

// The touch pad API changed in InkplateLibrary 11: display.readTouchpad(PAD1..PAD3)
// became display.touchpad.read(1..3), and the PAD* macros went away. Version 11
// also offers the pads only for the e-radionica Inkplate 10 (ARDUINO_INKPLATE10);
// the Soldered Inkplate 10 has none, so there the pads simply never fire.
#if defined(PAD1)  // InkplateLibrary 10.x and older
#define YAFT_HAS_TOUCHPADS 1
static bool padDown(uint8_t pad) {
    const uint8_t pins[3] = {PAD1, PAD2, PAD3};
    return display.readTouchpad(pins[pad - 1]);
}
#elif defined(ARDUINO_INKPLATE10)  // InkplateLibrary 11+
#define YAFT_HAS_TOUCHPADS 1
static bool padDown(uint8_t pad) { return display.touchpad.read(pad); }
#else
#define YAFT_HAS_TOUCHPADS 0
static bool padDown(uint8_t) { return false; }
#endif

// ---------------------------------------------------------------- tiny JSON helpers (flat object only)

static String jsonRaw(const String &body, const char *key) {
    String k = String("\"") + key + "\"";
    int i = body.indexOf(k);
    if (i < 0) return "";
    i = body.indexOf(':', i + k.length());
    if (i < 0) return "";
    i++;
    while (i < (int)body.length() && body[i] == ' ') i++;
    int end = i;
    if (body[i] == '"') {
        end = body.indexOf('"', i + 1);
        return body.substring(i + 1, end);
    }
    while (end < (int)body.length() && body[end] != ',' && body[end] != '}') end++;
    return body.substring(i, end);
}

static long jsonLong(const String &body, const char *key) { return jsonRaw(body, key).toInt(); }
static bool jsonBool(const String &body, const char *key) { return jsonRaw(body, key) == "true"; }

// ---------------------------------------------------------------- screen messages

static void showMessage(const char *line1, const char *line2 = "") {
    if (display.getDisplayMode() != INKPLATE_1BIT) display.selectDisplayMode(INKPLATE_1BIT);
    display.clearDisplay();
    display.setTextColor(BLACK);
    display.setTextSize(4);
    display.setCursor(40, 60);
    display.print(line1);
    display.setTextSize(2);
    display.setCursor(40, 120);
    display.print(line2);
    display.display();
    lastId = -1;  // next real frame gets a full refresh
}

static bool connectWifi() {
    if (WiFi.status() == WL_CONNECTED) return true;
    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASS);
    uint32_t start = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - start < WIFI_TIMEOUT_MS) delay(250);
    return WiFi.status() == WL_CONNECTED;
}

// ---------------------------------------------------------------- touch pads -> POST /command

static bool sendCommand(const char *cmd) {
    HTTPClient http;
    http.setTimeout(5000);
    if (!http.begin(String(YAFT_URL) + "/command")) return false;
    http.addHeader("Content-Type", "text/plain");
    int code = http.POST((uint8_t *)cmd, strlen(cmd));
    http.end();
    Serial.printf("command %s -> %d\n", cmd, code);
    return code == 200;
}

// Returns the command for a pad that was just touched (released -> touched), or nullptr.
static const char *touchedCommand() {
    if (!YAFT_HAS_TOUCHPADS) return nullptr;
    static bool wasDown[3] = {false, false, false};
    static uint32_t lastFire = 0;
    const uint8_t pads[3] = {PAD_PREVIOUS, PAD_REFRESH, PAD_NEXT};
    const char *cmds[3] = {"previous", "refresh", "next"};
    const char *fired = nullptr;
    for (int i = 0; i < 3; i++) {
        bool down = padDown(pads[i]);
        if (down && !wasDown[i] && millis() - lastFire > 400) {  // 400 ms debounce
            fired = cmds[i];
            lastFire = millis();
        }
        wasDown[i] = down;
    }
    return fired;
}

// ---------------------------------------------------------------- fetching

static bool fetchMeta(String &body) {
    HTTPClient http;
    http.setTimeout(5000);
    if (!http.begin(String(YAFT_URL) + "/frame.json")) return false;
    int code = http.GET();
    if (code == 200) body = http.getString();
    http.end();
    return code == 200;
}

static bool fetchFrame(size_t expected) {
    if (expected > frameCap) {
        free(frameBuf);
        frameBuf = (uint8_t *)ps_malloc(expected);  // the WROVER's 8 MB PSRAM
        frameCap = frameBuf ? expected : 0;
        if (!frameBuf) return false;
    }
    HTTPClient http;
    http.setTimeout(15000);
    if (!http.begin(String(YAFT_URL) + "/frame.bin")) return false;
    int code = http.GET();
    bool ok = false;
    if (code == 200 && (size_t)http.getSize() == expected) {
        WiFiClient *stream = http.getStreamPtr();
        size_t got = 0;
        uint32_t last = millis();
        while (got < expected && http.connected() && millis() - last < 15000) {
            size_t avail = stream->available();
            if (avail) {
                got += stream->readBytes(frameBuf + got, min(avail, expected - got));
                last = millis();
            } else {
                delay(2);
            }
        }
        ok = got == expected;
    }
    http.end();
    return ok;
}

// ---------------------------------------------------------------- drawing

static void drawBw1(int w, int h) {
    if (display.getDisplayMode() != INKPLATE_1BIT) display.selectDisplayMode(INKPLATE_1BIT);
    display.clearDisplay();
    display.drawBitmap(0, 0, frameBuf, w, h, BLACK);
}

static void drawGrey3(int w, int h) {
    if (display.getDisplayMode() != INKPLATE_3BIT) display.selectDisplayMode(INKPLATE_3BIT);
    display.clearDisplay();
    size_t i = 0;
    for (int y = 0; y < h; y++) {
        for (int x = 0; x < w; x++, i++) {
            uint8_t b = frameBuf[i >> 1];
            uint8_t v = (i & 1) ? (b & 0x0F) : (b >> 4);
            if (v < 7) display.drawPixel(x, y, v);  // 7 = white = already clear
        }
    }
}

void setup() {
    Serial.begin(115200);
    display.begin();
    showMessage("yaft", "connecting to Wi-Fi...");
    if (!connectWifi()) showMessage("No Wi-Fi", "check WIFI_SSID / WIFI_PASS in secrets.h");
}

void loop() {
    static uint32_t lastPoll = 0;
    static uint32_t fastUntil = 0;

    const char *cmd = touchedCommand();
    if (cmd && connectWifi() && sendCommand(cmd)) {
        fastUntil = millis() + FAST_POLL_FOR_MS;  // yaft redraws within seconds; pick it up quickly
    }

    uint32_t interval = millis() < fastUntil ? FAST_POLL_MS : yaftQuiet ? QUIET_POLL_MS : POLL_MS;
    if (lastPoll && millis() - lastPoll < interval) {
        delay(30);
        return;
    }
    lastPoll = millis();

    if (!connectWifi()) {
        if (lastId != -1) showMessage("No Wi-Fi", "retrying...");
        return;
    }
    String meta;
    if (!fetchMeta(meta)) {
        Serial.println("frame.json: no answer");
        return;  // keep showing the last frame; yaft may be restarting
    }
    yaftQuiet = jsonBool(meta, "quiet");
    long id = jsonLong(meta, "id");
    if (id <= 0 || id == lastId) return;

    String format = jsonRaw(meta, "format");
    int w = jsonLong(meta, "width"), h = jsonLong(meta, "height");
    size_t bytes = jsonLong(meta, "bytes");
    if (w != display.width() || h != display.height()) {
        showMessage("Wrong frame size", "set [config.display] profile to inkplate10_bw or inkplate10_grey");
        return;
    }
    if (!fetchFrame(bytes)) {
        Serial.println("frame.bin: download failed");
        return;
    }

    bool full = jsonBool(meta, "full") || lastId == -1 || partialsSinceFull >= MAX_PARTIALS;
    if (format == "bw1") {
        drawBw1(w, h);
    } else if (format == "grey3") {
        drawGrey3(w, h);
        full = true;  // partial updates only work in black-and-white mode
    } else {
        showMessage("Unknown frame format", format.c_str());
        return;
    }
    if (full) {
        display.display();
        partialsSinceFull = 0;
    } else {
        display.partialUpdate();
        partialsSinceFull++;
    }
    lastId = id;
}
