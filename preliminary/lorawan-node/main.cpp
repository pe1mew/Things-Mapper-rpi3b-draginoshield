// SPDX-License-Identifier: GPL-3.0-only
// Additional permission: see license.md (GPLv3 section 7)
/*
 * LoRaWAN Class A node for Raspberry Pi with Dragino LoRa GPS HAT
 * Uses RadioLib library
 *
 * Credentials are in credentials.h, which is not in the repository.
 */

// Platform configuration - MUST be before RadioLib
#include "radiolib_config.h"

#include <csignal>
#include <unistd.h>
#include <fstream>
#include <libgen.h>
#include <linux/limits.h>
#include <cstring>

// Include RadioLib
#include <RadioLib.h>

#include "gps.h"
#include "credentials.h"

// Include Raspberry Pi HAL
#include "hal/RPi/PiHal.h"

/*
 * Dragino LoRa GPS HAT pin definitions (BCM GPIO)
 * NSS:   GPIO 25
 * DIO0:  GPIO 4
 * RESET: GPIO 17
 * DIO1:  GPIO 23
 */
#define PIN_NSS     25
#define PIN_DIO0    4
#define PIN_RESET   17
#define PIN_DIO1    23

/* SPI configuration */
#define SPI_CHANNEL 0
#define SPI_SPEED   2000000

/* TX interval in seconds */
#define TX_INTERVAL 60

/* GPS receiver; stop other programs that read this port */
#define GPS_DEVICE  "/dev/ttyAMA0"
#define GPS_TIMEOUT 5000    /* ms */

/* Persistence file name */
#define SESSION_FILE_NAME "session.bin"

/* Session file path (in same directory as executable) */
static char sessionFilePath[PATH_MAX] = {0};

static const char* getSessionFilePath() {
    if (sessionFilePath[0] == '\0') {
        char exePath[PATH_MAX];
        ssize_t len = readlink("/proc/self/exe", exePath, sizeof(exePath) - 1);
        if (len > 0) {
            exePath[len] = '\0';
            char* dir = dirname(exePath);
            snprintf(sessionFilePath, sizeof(sessionFilePath), "%s/%s", dir, SESSION_FILE_NAME);
        } else {
            /* Fallback to current directory */
            strncpy(sessionFilePath, SESSION_FILE_NAME, sizeof(sessionFilePath) - 1);
        }
    }
    return sessionFilePath;
}

/* Join retry parameters (LoRaWAN compliant) */
#define JOIN_MAX_RETRIES     8
#define JOIN_INITIAL_DELAY   8    /* seconds - includes duty cycle margin */
#define JOIN_MAX_DELAY       120  /* seconds */
#define JOIN_DR_MIN          0    /* DR0 = SF12 (longest range) */
#define JOIN_DR_MAX          5    /* DR5 = SF7 (shortest range) */

/* Running flag for signal handler */
static volatile bool running = true;

/* Create HAL instance */
PiHal* hal = new PiHal(SPI_CHANNEL, SPI_SPEED);

/* Create radio module instance */
SX1276 radio = new Module(hal, PIN_NSS, PIN_DIO0, PIN_RESET, PIN_DIO1);

/* Create LoRaWAN node */
static const LoRaWANBand_t* region = &EU868;
LoRaWANNode node(&radio, region);

/*
 * Signal handler
 */
static void signalHandler(int sig) {
    (void)sig;
    printf("\nShutting down...\n");
    running = false;
}

/*
 * Total persistent storage size (Nonces + Session buffers)
 */
#define PERSIST_SIZE (RADIOLIB_LORAWAN_NONCES_BUF_SIZE + RADIOLIB_LORAWAN_SESSION_BUF_SIZE)

/*
 * Save session to file (both Nonces and Session buffers)
 */
static bool saveSession() {
    uint8_t* noncesBuffer = node.getBufferNonces();
    uint8_t* sessionBuffer = node.getBufferSession();
    if (noncesBuffer == nullptr || sessionBuffer == nullptr) {
        fprintf(stderr, "Failed to get session buffers\n");
        return false;
    }

    const char* path = getSessionFilePath();
    std::ofstream file(path, std::ios::binary);
    if (!file) {
        fprintf(stderr, "Failed to open %s for writing\n", path);
        return false;
    }

    /* Write Nonces buffer first, then Session buffer */
    file.write(reinterpret_cast<char*>(noncesBuffer), RADIOLIB_LORAWAN_NONCES_BUF_SIZE);
    file.write(reinterpret_cast<char*>(sessionBuffer), RADIOLIB_LORAWAN_SESSION_BUF_SIZE);
    file.close();

    printf("Session saved to %s (%d bytes)\n", path, PERSIST_SIZE);
    return true;
}

/*
 * Load session from file (both Nonces and Session buffers)
 */
static bool loadSession() {
    const char* path = getSessionFilePath();
    std::ifstream file(path, std::ios::binary | std::ios::ate);
    if (!file) {
        printf("No session file at %s\n", path);
        return false;
    }

    std::streamsize size = file.tellg();
    if (size != PERSIST_SIZE) {
        printf("Session file size mismatch (%lld != %d), will rejoin\n",
               (long long)size, PERSIST_SIZE);
        file.close();
        return false;
    }

    file.seekg(0, std::ios::beg);

    uint8_t noncesBuffer[RADIOLIB_LORAWAN_NONCES_BUF_SIZE];
    uint8_t sessionBuffer[RADIOLIB_LORAWAN_SESSION_BUF_SIZE];

    if (!file.read(reinterpret_cast<char*>(noncesBuffer), RADIOLIB_LORAWAN_NONCES_BUF_SIZE)) {
        fprintf(stderr, "Failed to read nonces from session file\n");
        return false;
    }
    if (!file.read(reinterpret_cast<char*>(sessionBuffer), RADIOLIB_LORAWAN_SESSION_BUF_SIZE)) {
        fprintf(stderr, "Failed to read session from session file\n");
        return false;
    }
    file.close();

    /* Restore Nonces first, then Session */
    int16_t state = node.setBufferNonces(noncesBuffer);
    if (state != RADIOLIB_ERR_NONE) {
        fprintf(stderr, "Failed to restore nonces: %d\n", state);
        return false;
    }

    state = node.setBufferSession(sessionBuffer);
    if (state == RADIOLIB_ERR_NETWORK_NOT_JOINED) {
        printf("Join counter restored, no session yet\n");
        return false;
    }
    if (state != RADIOLIB_ERR_NONE) {
        fprintf(stderr, "Failed to restore session: %d\n", state);
        return false;
    }

    printf("Session restored from %s (%lld bytes)\n", path, (long long)size);
    return true;
}

/*
 * Print hex buffer
 */
static void printHex(const uint8_t* data, size_t len) {
    for (size_t i = 0; i < len; i++) {
        printf("%02X", data[i]);
    }
}

/*
 * LoRaWAN-compliant join with backoff and DR cycling
 * Returns true on success, false on failure
 */
static bool joinWithRetry() {
    int16_t state;
    int retryCount = 0;
    int currentDR = JOIN_DR_MIN;  /* Start at DR0 (SF12) for best range */
    int delay = JOIN_INITIAL_DELAY;

    while (running && retryCount < JOIN_MAX_RETRIES) {
        /* Set data rate for this attempt */
        state = node.setDatarate(currentDR);
        if (state != RADIOLIB_ERR_NONE) {
            fprintf(stderr, "Warning: Failed to set DR%d: %d\n", currentDR, state);
        }

        printf("Join attempt %d/%d (DR%d/SF%d)...\n",
               retryCount + 1, JOIN_MAX_RETRIES, currentDR, 12 - currentDR);

        state = node.activateOTAA();

        if (state == RADIOLIB_LORAWAN_NEW_SESSION) {
            printf("Join successful!\n");
            return true;
        }

        /* Keep the DevNonce: the network refuses a number that was used before */
        saveSession();

        retryCount++;

        if (state == RADIOLIB_ERR_NO_JOIN_ACCEPT) {
            printf("No JoinAccept received\n");
        } else {
            printf("Join failed with error: %d\n", state);
        }

        if (retryCount >= JOIN_MAX_RETRIES) {
            break;
        }

        /* Cycle through data rates: DR0 -> DR1 -> ... -> DR5 -> DR0 */
        currentDR++;
        if (currentDR > JOIN_DR_MAX) {
            currentDR = JOIN_DR_MIN;
        }

        /* Exponential backoff with cap */
        printf("Waiting %d seconds before retry (duty cycle + backoff)...\n", delay);
        for (int i = 0; i < delay && running; i++) {
            sleep(1);
        }

        /* Increase delay for next retry (exponential backoff) */
        delay = delay * 2;
        if (delay > JOIN_MAX_DELAY) {
            delay = JOIN_MAX_DELAY;
        }
    }

    fprintf(stderr, "Join failed after %d attempts\n", retryCount);
    return false;
}

/*
 * Main
 */
int main() {
    /* Ensure clean output at start */
    fflush(stdout);
    fflush(stderr);

    printf("=====================================\n");
    printf("LoRaWAN Class A Node (RadioLib)\n");
    printf("Raspberry Pi with Dragino LoRa HAT\n");
    printf("=====================================\n\n");
    fflush(stdout);

    /* Setup signal handlers */
    signal(SIGINT, signalHandler);
    signal(SIGTERM, signalHandler);

    /* Print credentials */
    printf("LoRaWAN Credentials:\n");
    printf("  JoinEUI: %016llX\n", (unsigned long long)joinEUI);
    printf("  DevEUI:  %016llX\n", (unsigned long long)devEUI);
    printf("\n");
    if (devEUI == 0) {
        fprintf(stderr, "Fill in credentials.h first\n");
        return 1;
    }

    /* Initialize HAL */
    printf("Initializing HAL...\n");
    hal->init();

    /* Initialize radio */
    printf("Initializing radio...\n");
    int16_t state = radio.begin();
    if (state != RADIOLIB_ERR_NONE) {
        fprintf(stderr, "Radio initialization failed: %d\n", state);
        hal->term();
        return 1;
    }
    printf("Radio initialized (SX1276)\n");

    /* Setup OTAA credentials */
    state = node.beginOTAA(joinEUI, devEUI, nwkKey, appKey);
    if (state != RADIOLIB_ERR_NONE) {
        fprintf(stderr, "OTAA setup failed: %d\n", state);
        hal->term();
        return 1;
    }

    /*
     * Fill in the header of the Nonces buffer before joining. RadioLib does this only
     * when the buffer is read, but signs the buffer during the join; without this the
     * first saved session does not match its Nonces and is discarded on restart.
     */
    (void)node.getBufferNonces();

    /* Try to restore session */
    bool sessionRestored = loadSession();

    if (!sessionRestored) {
        /* Join network with retry and DR cycling */
        printf("Joining LoRaWAN network...\n");
        if (!joinWithRetry()) {
            hal->term();
            return 1;
        }
        saveSession();
    } else {
        /* Activate restored session */
        state = node.activateOTAA();
        if (state == RADIOLIB_LORAWAN_SESSION_RESTORED) {
            printf("Session activated\n");
        } else if (state != RADIOLIB_ERR_NONE) {
            fprintf(stderr, "Session activation failed: %d, will rejoin\n", state);
            if (!joinWithRetry()) {
                hal->term();
                return 1;
            }
            saveSession();
        }
    }

    /* Main loop */
    printf("\nEntering main loop (press Ctrl+C to exit)\n\n");

    uint32_t counter = 0;
    while (running) {
        /* Send only a fresh position with a real fix */
        GpsPosition pos;
        if (!gpsReadPosition(GPS_DEVICE, GPS_TIMEOUT, pos)) {
            printf("No GPS fix, nothing sent. Retrying in %d seconds\n\n", TX_INTERVAL);
            for (int i = 0; i < TX_INTERVAL && running; i++) {
                sleep(1);
            }
            continue;
        }
        uint8_t payload[GPS_PAYLOAD_SIZE];
        gpsEncode(pos, payload);
        printf("Position %.6f, %.6f, %.1f m, HDOP %.1f, %d satellites\n",
               pos.latitude, pos.longitude, pos.altitude, pos.hdop, pos.satellites);

        printf("Sending uplink #%u...\n", counter++);

        /* Send uplink */
        uint8_t downlinkPayload[256];
        size_t downlinkLen = 0;
        state = node.sendReceive(payload, sizeof(payload), 1, downlinkPayload, &downlinkLen);

        if (state == RADIOLIB_ERR_NONE) {
            printf("Uplink sent successfully\n");
        } else if (state == RADIOLIB_ERR_RX_TIMEOUT) {
            printf("Uplink sent, no downlink received\n");
        } else if (state > 0) {
            printf("Uplink sent, downlink received in RX%d\n", state);
            if (downlinkLen > 0) {
                printf("  Downlink (%zu bytes): ", downlinkLen);
                printHex(downlinkPayload, downlinkLen);
                printf("\n");
            }
        } else {
            fprintf(stderr, "Send failed: %d\n", state);
        }

        /* Save session after each TX */
        saveSession();

        /* Wait for next TX */
        printf("Next uplink in %d seconds\n\n", TX_INTERVAL);
        for (int i = 0; i < TX_INTERVAL && running; i++) {
            sleep(1);
        }
    }

    /* Cleanup */
    printf("Cleaning up...\n");
    hal->term();
    delete hal;

    printf("Goodbye!\n");
    return 0;
}
