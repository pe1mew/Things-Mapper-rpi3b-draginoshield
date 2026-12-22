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
