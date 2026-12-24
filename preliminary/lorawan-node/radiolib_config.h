// SPDX-License-Identifier: GPL-3.0-only
// Additional permission: see license.md (GPLv3 section 7)
/*
 * RadioLib configuration for Raspberry Pi with lgpio
 * Include this BEFORE RadioLib.h
 */
#ifndef RADIOLIB_CONFIG_H
#define RADIOLIB_CONFIG_H

// Force generic (non-Arduino) build
#undef ARDUINO

// Include standard headers before RadioLib
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <cstdlib>

#endif // RADIOLIB_CONFIG_H
