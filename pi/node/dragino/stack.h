// SPDX-License-Identifier: GPL-3.0-only
// Additional permission: see license.md (GPLv3 section 7)
/* What the node program needs from a LoRaWAN stack. Two implementations: stack_radiolib.cpp
 * for the Dragino HAT, stack_fake.cpp for tests without a radio. */
#pragma once
#include <cstdint>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <vector>

double now();                                  // seconds, a clock that only runs forward
double airtime(int dr, size_t length);         // seconds, for a whole frame of `length` bytes, EU868 DR0 to DR5

struct Keys {
    uint64_t devEui = 0, joinEui = 0;
    uint8_t appKey[16] = {};
    bool hasNwkKey = false;                    // LoRaWAN 1.1
    uint8_t nwkKey[16] = {};
};

struct Downlink {
    double end = 0;                            // time of the end of the reception
    int window = 0;
    double rssi = 0, snr = 0;
    std::optional<int> dr = {};
    std::optional<uint32_t> frequency = {};    // Hz
    uint32_t fcnt = 0;
    int port = 0;                              // 0: no application data
    std::vector<uint8_t> payload = {};
    bool ack = false, confirmed = false, pending = false;
    std::optional<std::pair<int, int>> linkCheck = {};  // margin, gateways
};

struct Result {
    std::string reason, text;                  // of a refusal: nothing was sent; else empty
    double end = 0, air = 0;                   // end of the last transmission, airtime of all of them
    int transmissions = 1;
    int dr = 0, power = 0;
    std::optional<uint32_t> frequency;
    uint32_t fcnt = 0;
    std::optional<Downlink> downlink;
    std::string error;                         // for the log
    bool broken = false;                       // the radio must be started anew
};

struct Uplink {
    std::vector<uint8_t> payload;
    int port = 1;
    std::optional<int> dr, power;              // empty: as ADR says
    std::optional<uint32_t> frequency;         // Hz; empty: the stack picks the channel. Else sent once
    bool confirmed = false, linkCheck = false;
};

struct Status {
    bool joined = false;
    uint32_t devAddr = 0;
    std::optional<uint32_t> fcnt, fcntDown;
    int dr = 5, power = 14;
    double dutyLimit = 0.01;                   // set by the region, or stricter by the network
    double rxDelay = 1;
    std::vector<uint32_t> frequencies;         // Hz, of the channels the network allows now
};

/* join() and send() last until the receive windows are closed. While they run, nothing else of the
 * stack may be called. store() is called before a counter is used on air and after each change. */
class Stack {
public:
    using Store = std::function<void(const std::string& nonces, const std::string& session)>;
    virtual ~Stack() = default;
    virtual std::string begin() = 0;           // starts the radio; returns an error or ""
    virtual void setKeys(const Keys& keys, const std::string& nonces, const std::string& session) = 0;
    virtual Result join(int dr, int power) = 0;
    virtual Result send(const Uplink& uplink) = 0;
    virtual Status status() = 0;
    virtual std::string name() = 0;
    virtual std::string radio() = 0;
    Store store;
};

std::unique_ptr<Stack> makeStack();
