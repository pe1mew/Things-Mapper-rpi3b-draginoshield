// SPDX-License-Identifier: GPL-3.0-only
// Additional permission: see license.md (GPLv3 section 7)
/* A simulated radio for tests. FAKE_RESULTS lists what comes back, separated by commas:
 * none, data, mac, ack, denied, tx-error, mask (the network switches the last channel off); when the list is used up, joins are accepted and uplinks
 * get no answer. The windows close 0.3 s after an uplink. */
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <sstream>
#include <thread>

#include "stack.h"

namespace {

class FakeStack : public Stack {
public:
    FakeStack() {
        const char* list = getenv("FAKE_RESULTS");
        std::istringstream in(list ? list : "");
        for (std::string word; std::getline(in, word, ',');) results.push_back(word);
    }
    std::string begin() override { return getenv("FAKE_BROKEN") ? "no chip" : ""; }

    void setKeys(const Keys&, const std::string& nonces, const std::string& session) override {
        nonce = nonces.empty() ? 0 : atoi(nonces.c_str());
        joined = !session.empty();
        up = joined ? atoi(session.c_str()) : 0;
    }

    Result join(int dr, int power) override {
        joined = false;
        store(std::to_string(++nonce), "");
        fprintf(stderr, "ON AIR join nonce %d\n", nonce);
        Result r = transmit(dr, power, 23);
        if (next("accepted") != "denied") {
            joined = true;
            up = down = 0;
            channels = ALL;
            r.downlink = Downlink{.end = now(), .rssi = -88, .snr = 9};
        }
        store(std::to_string(nonce), joined ? "0" : "");
        return r;
    }

    Result send(const Uplink& u) override {
        int dr = u.dr.value_or(3), power = u.power.value_or(10);
        if (u.frequency == 868300000 && dr == 0) {   // for the test: no SF12 on this one
            Result r;
            r.reason = "not_possible";
            return r;
        }
        std::string result = next("none");
        if (result == "tx-error") {
            Result r;
            r.reason = "radio";
            return r;
        }
        store(std::to_string(nonce), std::to_string(up + 1));
        fprintf(stderr, "ON AIR uplink fcnt %u\n", up);
        Result r = transmit(dr, power, 13 + u.payload.size() + u.linkCheck);
        r.fcnt = up++;
        if (u.frequency) r.frequency = u.frequency;
        if (result == "mask") channels.pop_back();
        if (result != "none") {
            Downlink d{.end = now(), .window = 1, .rssi = -97, .snr = 7.5, .dr = dr, .frequency = 868300000, .fcnt = down++};
            if (result == "data") {
                d.port = 10;
                d.payload = {1, 0x64};
            }
            d.ack = u.confirmed && result == "ack";
            if (u.linkCheck) d.linkCheck = {12, 3};
            r.downlink = d;
        }
        return r;
    }

    Status status() override {
        Status s;
        s.joined = joined;
        s.devAddr = 0x260B1A2C;
        if (up) s.fcnt = up - 1;
        if (down) s.fcntDown = down - 1;
        if (joined) s.frequencies = channels;
        return s;
    }
    std::string name() override { return "simulated"; }
    std::string radio() override { return "simulated"; }

private:
    std::vector<std::string> results;
    int nonce = 0;
    bool joined = false;
    uint32_t up = 0, down = 0;
    static inline const std::vector<uint32_t> ALL = {868100000, 868300000, 868500000, 867100000,
                                                     867300000, 867500000, 867700000, 867900000};
    std::vector<uint32_t> channels = ALL;

    std::string next(const std::string& otherwise) {
        if (results.empty()) return otherwise;
        std::string r = results.front();
        results.erase(results.begin());
        return r;
    }
    static Result transmit(int dr, int power, size_t length) {
        Result r;
        r.dr = dr;
        r.power = power;
        r.air = airtime(dr, length);
        std::this_thread::sleep_for(std::chrono::duration<double>(r.air));
        r.end = now();
        r.frequency = 868300000;
        std::this_thread::sleep_for(std::chrono::milliseconds(300));
        return r;
    }
};

}  // namespace

std::unique_ptr<Stack> makeStack() { return std::make_unique<FakeStack>(); }
