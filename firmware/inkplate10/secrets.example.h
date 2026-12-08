// Copy to secrets.h (kept out of git) and fill in.
#pragma once

// The network the screen joins: the Pi's own hotspot (deploy/hotspot.sh prints these
// three lines for you), or your home Wi-Fi.
#define WIFI_SSID "yaft-screen"
#define WIFI_PASS "your-password"

// Where yaft is running with [config.display] driver = "http".
// On the Pi's hotspot the Pi is always 10.42.0.1. On home Wi-Fi use the Pi's
// (reserved) IP address; .local names don't always resolve on the ESP32.
#define YAFT_URL "http://10.42.0.1:8080"
