// SPDX-License-Identifier: GPL-3.0-only
// Additional permission: see license.md (GPLv3 section 7)
/*
 * GPS position from the L80 receiver, and its LoRaWAN payload format.
 */
#include "gps.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <string>
#include <vector>

#include <fcntl.h>
#include <poll.h>
#include <termios.h>
#include <unistd.h>

static bool checksumOk(const char* s) {
    const char* star = strchr(s, '*');
    if (s[0] != '$' || !star || strlen(star) < 3) {
        return false;
    }
    uint8_t sum = 0;
    for (const char* p = s + 1; p < star; p++) {
        sum ^= (uint8_t)*p;
    }
    char hex[3] = { star[1], star[2], '\0' };
    char* end;
    return strtoul(hex, &end, 16) == sum && *end == '\0';
}

/* NMEA ddmm.mmmm to degrees */
static double toDegrees(const std::string& value) {
    double raw = atof(value.c_str());
    double degrees = floor(raw / 100.0);
    return degrees + (raw - degrees * 100.0) / 60.0;
}

bool gpsParseGga(const char* sentence, GpsPosition& pos) {
    if (!checksumOk(sentence) || strncmp(sentence + 3, "GGA,", 4) != 0) {
        return false;
    }
    std::vector<std::string> f(1);
    for (const char* p = sentence; *p != '*'; p++) {
        if (*p == ',') {
            f.emplace_back();
        } else {
            f.back() += *p;
        }
    }
    /* 2,3 latitude; 4,5 longitude; 6 fix quality; 7 satellites; 8 HDOP; 9 altitude */
    if (f.size() < 10 || f[2].empty() || f[3].empty() || f[4].empty() || f[5].empty() ||
        f[8].empty() || f[9].empty()) {
        return false;
    }
    int quality = atoi(f[6].c_str());
    if (quality < 1 || quality > 5) {   /* 0 no fix, 6 estimated, 7 manual, 8 simulated */
        return false;
    }
    pos.latitude = toDegrees(f[2]) * (f[3] == "S" ? -1 : 1);
    pos.longitude = toDegrees(f[4]) * (f[5] == "W" ? -1 : 1);
    pos.satellites = atoi(f[7].c_str());
    pos.hdop = atof(f[8].c_str());
    pos.altitude = atof(f[9].c_str());
    return fabs(pos.latitude) <= 90.0 && fabs(pos.longitude) <= 180.0;
}

static long nowMs() {
    timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000L + t.tv_nsec / 1000000L;
}

bool gpsReadPosition(const char* device, int timeoutMs, GpsPosition& pos) {
    int fd = open(device, O_RDONLY | O_NOCTTY | O_NONBLOCK);
    if (fd < 0) {
        perror(device);
        return false;
    }
    termios tty;
    if (tcgetattr(fd, &tty) == 0) {
        cfmakeraw(&tty);
        cfsetspeed(&tty, B9600);
        tty.c_cflag |= CLOCAL | CREAD;
        tcsetattr(fd, TCSANOW, &tty);
    }
    tcflush(fd, TCIFLUSH);      /* only a position from now on, not a buffered one */

    bool found = false;
    std::string line;
    long end = nowMs() + timeoutMs;
    for (long left = timeoutMs; !found && left > 0; left = end - nowMs()) {
        pollfd p = { fd, POLLIN, 0 };
        char buf[128];
        if (poll(&p, 1, (int)left) <= 0) {
            break;
        }
        ssize_t n = read(fd, buf, sizeof(buf));
        if (n <= 0) {
            break;
        }
        for (ssize_t i = 0; i < n && !found; i++) {
            if (buf[i] == '$') {
                line.clear();
            }
            if (buf[i] == '\r' || buf[i] == '\n') {
                found = gpsParseGga(line.c_str(), pos);
                line.clear();
            } else if (line.size() < 120) {
                line += buf[i];
            }
        }
    }
    close(fd);
    return found;
}

void gpsEncode(const GpsPosition& pos, uint8_t out[GPS_PAYLOAD_SIZE]) {
    uint32_t lat = (uint32_t)lround((pos.latitude + 90.0) / 180.0 * 16777215.0);
    uint32_t lon = (uint32_t)lround((pos.longitude + 180.0) / 360.0 * 16777215.0);
    uint16_t alt = (uint16_t)(int16_t)lround(std::clamp(pos.altitude, -32768.0, 32767.0));
    out[0] = lat >> 16;
    out[1] = lat >> 8;
    out[2] = lat;
    out[3] = lon >> 16;
    out[4] = lon >> 8;
    out[5] = lon;
    out[6] = alt >> 8;
    out[7] = alt;
    out[8] = (uint8_t)lround(std::clamp(pos.hdop * 10.0, 0.0, 255.0));
}
