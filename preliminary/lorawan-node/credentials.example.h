// SPDX-License-Identifier: GPL-3.0-only
// Additional permission: see license.md (GPLv3 section 7)
/*
 * LoRaWAN credentials. Copy to credentials.h and fill in the values from your
 * network console. credentials.h is ignored by git: never commit real keys.
 */
#ifndef CREDENTIALS_H
#define CREDENTIALS_H

#include <cstdint>

static const uint64_t joinEUI = 0x0000000000000000;
static const uint64_t devEUI  = 0x0000000000000000;

static uint8_t appKey[16] = { 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
                              0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00 };

/* LoRaWAN 1.0.x: the same value as appKey */
static uint8_t nwkKey[16] = { 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
                              0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00 };

#endif
