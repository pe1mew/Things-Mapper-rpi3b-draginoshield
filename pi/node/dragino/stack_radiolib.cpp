// SPDX-License-Identifier: GPL-3.0-only
// Additional permission: see license.md (GPLv3 section 7)
/* RadioLib on the SX1276 of the Dragino LoRa/GPS HAT. */
#undef ARDUINO
#include <algorithm>
#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <random>
#include <unistd.h>

#include <RadioLib.h>
#include "hal/RPi/PiHal.h"

#include "stack.h"

namespace {

constexpr int NSS = 25, DIO0 = 4, RESET = 17, DIO1 = 23;     // BCM numbers

std::string hex(const uint8_t* data, size_t length) {
    std::string text;
    char two[3];
    for (size_t i = 0; i < length; i++) {
        snprintf(two, sizeof two, "%02X", data[i]);
        text += two;
    }
    return text;
}

std::vector<uint8_t> bytes(const std::string& text) {
    std::vector<uint8_t> data;
    for (size_t i = 0; i + 1 < text.size(); i += 2) data.push_back(std::stoi(text.substr(i, 2), nullptr, 16));
    return data;
}

/* Reaches the counters and times that RadioLib keeps to itself. */
class Node : public LoRaWANNode {
public:
    /* What must be kept, as RadioLib last wrote it. Its callbacks are plain functions, hence static. */
    static inline std::string nonces, session;

    Node(PhysicalLayer* phy) : LoRaWANNode(phy, &EU868) {
        setCallbackStorePersistence([](uint8_t* data, size_t size) { nonces = hex(data, size); });
        setCallbackRestorePersistence([](uint8_t* data, size_t size) { restore(nonces, data, size); });
        setCallbackStoreSession([](uint8_t* data, size_t size) { session = hex(data, size); });
        setCallbackRestoreSession([](uint8_t* data, size_t size) { restore(session, data, size); });
    }
    void save() {
        savePersistenceBuffer();
        if (isActivated()) saveSessionBuffer();
        else session.clear();
    }
    /* What must be found after a loss of power during the coming transmission: its counter is used. */
    void saveBeforeJoin() {
        devNonce += 1;
        savePersistenceBuffer();
        devNonce -= 1;
        session.clear();
    }
    void saveBeforeUplink() {
        fCntUp += 1;
        saveSessionBuffer();
        fCntUp -= 1;
    }
    int16_t restoreJoinCounter() { return loadPersistenceBuffer(); }
    bool used() const { return fCntUp > 0; }
    int power() const { return txPowerMax - 2 * txPowerSteps; }
    int dr() const { return channels[RADIOLIB_LORAWAN_UPLINK].dr; }
    uint32_t frequency(int channel) const { return channels[channel].freq * 100; }
    RadioLibTime_t uplinkEnd() const { return tUplinkEnd; }
    RadioLibTime_t downlinkEnd() const { return tDownlink; }
    uint32_t networkDutyCycle() const { return dutyCycle; }    // ms per hour
    double rxDelay() const { return rxDelays[RADIOLIB_LORAWAN_RX1] / 1000.0; }

    std::vector<uint32_t> frequencies() const {
        std::vector<uint32_t> list;
        for (int i = 0; i < RADIOLIB_LORAWAN_MAX_NUM_DYNAMIC_CHANNELS; i++) {
            uint32_t hz = dynamicChannels[RADIOLIB_LORAWAN_UPLINK][i].freq * 100;
            if (allowed(i) && hz && std::find(list.begin(), list.end(), hz) == list.end()) list.push_back(hz);
        }
        return list;
    }
    /* The next uplink goes on this channel, once. Only the list of channels whose turn it is changes,
     * not what the network has set. False: not allowed at the present data rate. */
    bool choose(uint32_t hz) {
        for (int i = 0; i < RADIOLIB_LORAWAN_MAX_NUM_DYNAMIC_CHANNELS; i++) {
            const LoRaWANChannel_t& c = dynamicChannels[RADIOLIB_LORAWAN_UPLINK][i];
            if (!allowed(i) || c.freq * 100 != hz || dr() < c.drMin || dr() > c.drMax) continue;
            memset(channelFlags, 0, sizeof channelFlags);
            channelFlags[i / 16] = 1 << (i % 16);
            once = true;
            return true;
        }
        return false;
    }
    /* After that uplink: the number of repeats is again what the network wants. */
    void release() {
        if (repeats && adrFCnt != RADIOLIB_LORAWAN_FCNT_NONE) nbTrans = repeats;   // else ADR has just reset it
        repeats = 0;
        once = false;
    }

protected:
    /* RadioLib repeats an uplink while nothing is received. A downlink ends that by itself, so the
     * number is only changed when no command of the network can have come. */
    int16_t receiveDownlink() override {
        int16_t window = LoRaWANNode::receiveDownlink();
        if (once && window == 0 && nbTrans > 1) {
            repeats = nbTrans;
            nbTrans = 1;
        }
        return window;
    }

private:
    bool once = false;
    uint8_t repeats = 0;

    bool allowed(int channel) const { return channelMasks[channel / 16] & (1 << (channel % 16)); }
    static void restore(const std::string& text, uint8_t* data, size_t size) {
        std::vector<uint8_t> b = bytes(text);
        memset(data, 0, size);                  // RadioLib refuses a buffer of zeroes
        if (b.size() == size) memcpy(data, b.data(), size);
    }
};

/* RadioLib's LoRaWAN expects all interrupts on one pin; its wiki (LoRaWAN: radio compatibility) has
 * DIO0 and DIO1 of this chip wired together. The HAT has them on separate pins, so both are watched
 * here. DIO1 reports that nothing was received: without it the first window stays open for the longest
 * message, at SF11 and SF12 past the start of the second. */
class Radio : public SX1276 {
public:
    using SX1276::SX1276;
    void setIrqAction(void (*action)(void), bool rising = true) override {
        SX1276::setIrqAction(action, rising);
        setDio1Action(action, getMod()->hal->GpioInterruptRising);
    }
    void clearIrqAction() override {
        SX1276::clearIrqAction();
        clearDio1Action();
    }
};

class RadioLibStack : public Stack {
public:
    std::string begin() override {
        int16_t state = hal.init();
        ConfigLoRa_t config;                    // LoRaWAN sets the rest for each transmission
        config.frequency = 868100000;
        if (state == RADIOLIB_ERR_NONE) state = radio_.begin(config);
        ready = state == RADIOLIB_ERR_NONE;
        // RadioLib does this only at a join: a restored session would repeat the same channels each start
        srand(std::random_device{}());
        return ready ? "" : "SX1276 does not start: " + std::to_string(state);
    }

    ~RadioLibStack() override {
        if (ready) radio_.sleep();
        hal.term();
    }

    void setKeys(const Keys& k, const std::string& nonces, const std::string& session) override {
        keys = k;
        Node::nonces = nonces;
        Node::session = session;
        renew();
        if (!session.empty()) {
            int16_t state = node->loadBuffers();
            if (state == RADIOLIB_ERR_NONE) state = node->activateOTAA();   // sends nothing
            if (!node->isActivated()) fprintf(stderr, "session not restored: %d\n", state);
        }
        if (node->isActivated()) {
            uint32_t down = std::max(node->getNFCntDown(), node->getAFCntDown());
            if (down) lastDown = down;
        }
    }

    Result join(int dr, int power) override {
        // A new object: after a join on a 1.0 network this one has forgotten that it can do 1.1
        renew();
        Result r;
        int16_t state = node->setDatarate(dr);
        if (state == RADIOLIB_ERR_NONE) state = node->setTxPower(power);
        if (state != RADIOLIB_ERR_NONE) return refuse(r, state);
        r.dr = node->dr();
        r.power = node->power();
        node->saveBeforeJoin();
        store(Node::nonces, Node::session);
        RadioLibTime_t before = node->uplinkEnd();
        state = node->activateOTAA();
        r.air = airtime(r.dr, 23);
        if (!transmitted(state, before)) return refuse(r, state);
        r.end = when(node->uplinkEnd());
        r.frequency = node->frequency(RADIOLIB_LORAWAN_UPLINK);
        if (state == RADIOLIB_LORAWAN_NEW_SESSION) {
            Downlink d;
            d.end = when(node->downlinkEnd());
            d.rssi = radio_.getRSSI();
            d.snr = radio_.getSNR();
            r.downlink = d;
        } else if (state != RADIOLIB_ERR_NO_JOIN_ACCEPT) {
            r.broken = state == RADIOLIB_ERR_TX_TIMEOUT;
            r.error = "join: " + std::to_string(state);
        }
        save();
        return r;
    }

    Result send(const Uplink& u) override {
        Result r;
        int16_t state = RADIOLIB_ERR_NONE;
        node->setADR(!u.dr);
        // Only when it changes: each setting makes RadioLib forget which channels had their turn
        if (u.dr && *u.dr != node->dr()) state = node->setDatarate(*u.dr);
        if (state == RADIOLIB_ERR_NONE && u.power && *u.power != node->power()) state = node->setTxPower(*u.power);
        if (state != RADIOLIB_ERR_NONE) return refuse(r, state);
        // ADR may choose 16 dBm EIRP; with the antenna of the HAT that is 14 dBm at the connector
        if (!u.power && node->power() > 14) node->setTxPower(14);
        state = node->testPayloadLength(u.payload.size() + (u.linkCheck ? 1 : 0));
        if (state != RADIOLIB_ERR_NONE) return refuse(r, state);
        if (u.frequency && !node->choose(*u.frequency)) {
            r.reason = "not_possible";
            r.text = "the channel does not allow this data rate";
            return r;
        }
        if (u.linkCheck) node->sendMacCommandReq(RADIOLIB_LORAWAN_MAC_LINK_CHECK);
        size_t length = 13 + u.payload.size() + node->getMacUplinkLen();
        r.dr = node->dr();
        r.power = node->power();
        node->saveBeforeUplink();
        store(Node::nonces, Node::session);

        LoRaWANEvent_t up = {}, down = {};
        uint8_t data[256];
        size_t size = 0;
        RadioLibTime_t before = node->uplinkEnd();
        state = node->sendReceive(u.payload.data(), u.payload.size(), u.port, data, &size, u.confirmed, &up, &down);
        node->release();
        if (state <= 0 && !transmitted(state, before)) {
            save();
            return refuse(r, state);
        }
        r.end = when(node->uplinkEnd());
        r.fcnt = node->getFCntUp();
        r.frequency = node->frequency(RADIOLIB_LORAWAN_UPLINK);
        if (up.freq > 0) {                      // not after an error of the transmitter
            r.dr = up.datarate;
            r.power = up.power;
            r.transmissions = std::max(1, up.nbTrans + (state != 0 ? 1 : 0));   // a downlink ends its loop early
        }
        r.air = airtime(r.dr, length) * r.transmissions;
        if (state > 0) {
            Downlink d;
            d.end = when(node->downlinkEnd());
            d.window = state;
            d.rssi = radio_.getRSSI();
            d.snr = radio_.getSNR();
            d.dr = down.datarate;
            d.frequency = node->frequency(state);    // the window; down.freq has the wrong unit in 8.0.0
            d.fcnt = down.fCnt;
            d.ack = down.confirming;
            d.confirmed = down.confirmed;
            d.pending = down.frmPending;
            if (down.fPort > 0 && size > 0) {
                d.port = down.fPort;
                d.payload.assign(data, data + size);
            }
            uint8_t margin = 0, gateways = 0;
            if (u.linkCheck && node->getMacLinkCheckAns(&margin, &gateways) == RADIOLIB_ERR_NONE)
                d.linkCheck = {margin, gateways};
            lastDown = d.fcnt;
            r.downlink = d;
        } else if (state < 0) {
            r.error = "uplink: " + std::to_string(state);
            r.broken = state == RADIOLIB_ERR_TX_TIMEOUT;
        }
        save();
        return r;
    }

    Status status() override {
        Status s;
        if (!node) return s;
        s.joined = node->isActivated();
        s.dr = node->dr();
        s.power = node->power();
        if (s.joined) {
            s.devAddr = node->getDevAddr();
            if (node->used()) s.fcnt = node->getFCntUp();
            s.fcntDown = lastDown;
            s.rxDelay = node->rxDelay();
            s.frequencies = node->frequencies();
            // RadioLib starts with 0.78 %, the power of two below 1 %: only less is a wish of the network
            uint32_t limit = node->networkDutyCycle();
            if (limit > 0 && limit < 28000) s.dutyLimit = limit / 3600000.0;
        }
        return s;
    }

    std::string name() override {
        return "RadioLib " + std::to_string(RADIOLIB_VERSION_MAJOR) + "." + std::to_string(RADIOLIB_VERSION_MINOR) +
               "." + std::to_string(RADIOLIB_VERSION_PATCH);
    }
    std::string radio() override { return "SX1276 (Dragino LoRa/GPS HAT)"; }

private:
    struct Hal : PiHal {
        using PiHal::PiHal;
        /* RadioLib waits for the windows in a loop: without this pause it fills a processor core. */
        void yield() override { usleep(200); }
        /* PiHal takes the time of day. The Pi has no clock of its own, so that can jump when the
           network sets it, and a jump between an uplink and its windows costs the downlink. */
        unsigned long millis() override { return micros() / 1000; }
        unsigned long micros() override {
            timespec t;
            clock_gettime(CLOCK_MONOTONIC, &t);
            return t.tv_sec * 1000000UL + t.tv_nsec / 1000;
        }
    } hal{0, 2000000};
    Radio radio_{new Module(&hal, NSS, DIO0, RESET, DIO1)};
    std::unique_ptr<Node> node;
    Keys keys;
    std::optional<uint32_t> lastDown;
    bool ready = false;

    /* A node with these keys and the stored join counters, without a session. */
    void renew() {
        node = std::make_unique<Node>(&radio_);
        lastDown.reset();
        node->beginOTAA(keys.joinEui, keys.devEui, keys.hasNwkKey ? keys.nwkKey : nullptr, keys.appKey);
        if (Node::nonces.empty()) return;
        int16_t state = node->restoreJoinCounter();
        if (state != RADIOLIB_ERR_NONE)
            fprintf(stderr, "join counter not restored: %d\n", state);
    }

    void save() {
        node->save();
        store(Node::nonces, Node::session);
    }

    /* RadioLib's times are milliseconds of the clock in Hal. */
    double when(RadioLibTime_t time) { return now() - uint32_t(hal.millis() - time) / 1000.0; }

    bool transmitted(int16_t state, RadioLibTime_t before) {
        return state == RADIOLIB_LORAWAN_NEW_SESSION || node->uplinkEnd() != before;
    }

    static Result refuse(Result r, int16_t state) {
        switch (state) {
        case RADIOLIB_ERR_NETWORK_NOT_JOINED: r.reason = "not_joined"; break;
        case RADIOLIB_ERR_PACKET_TOO_LONG: r.reason = "not_possible"; r.text = "payload too long for the data rate"; break;
        case RADIOLIB_ERR_MAC_ANSWERS_PENDING: r.reason = "not_possible"; r.text = "payload too long now: the frame also carries answers to the network"; break;
        case RADIOLIB_ERR_INVALID_DATA_RATE:
        case RADIOLIB_ERR_INVALID_OUTPUT_POWER: r.reason = "not_possible"; r.text = "not allowed by the network"; break;
        default: r.reason = "radio"; r.text = "RadioLib " + std::to_string(state);
        }
        return r;
    }
};

}  // namespace

std::unique_ptr<Stack> makeStack() { return std::make_unique<RadioLibStack>(); }
