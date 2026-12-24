// SPDX-License-Identifier: GPL-3.0-only
// Additional permission: see license.md (GPLv3 section 7)
/*
 * GPS position from the L80 receiver, and its LoRaWAN payload format.
 */
#ifndef GPS_H
#define GPS_H

#include <cstddef>
#include <cstdint>

struct GpsPosition {
    double latitude;    /* degrees, south negative */
    double longitude;   /* degrees, west negative */
    double altitude;    /* metres above sea level */
    double hdop;
    int satellites;
};

#define GPS_PAYLOAD_SIZE 9

/* Parse a GGA sentence. Returns true only for a valid checksum and a real fix. */
bool gpsParseGga(const char* sentence, GpsPosition& pos);

/* Wait for the next position from the receiver; false when there is no fix in time. */
bool gpsReadPosition(const char* device, int timeoutMs, GpsPosition& pos);

/*
 * Payload, high byte first:
 *   0-2 latitude   (lat + 90) / 180 * 16777215
 *   3-5 longitude  (lon + 180) / 360 * 16777215
 *   6-7 altitude   signed, metres
 *   8   HDOP * 10
 */
void gpsEncode(const GpsPosition& pos, uint8_t out[GPS_PAYLOAD_SIZE]);

#endif
