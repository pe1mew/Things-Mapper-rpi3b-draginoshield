// SPDX-License-Identifier: GPL-3.0-only
// Additional permission: see license.md (GPLv3 section 7)
/* Node program: connects the radio of the Dragino LoRa/GPS HAT to the Things Mapper node
 * interface 0.3, on a Unix socket. EU868, class A.
 * Contract: document 11 of https://github.com/pe1mew/Things-Mapper
 *
 *   things-mapper-dragino [--socket PATH] [--state FILE]
 *
 * One thread runs the interface. A second one runs one join or uplink at a time, because the
 * stack returns only after the receive windows. */
#include <algorithm>
#include <cerrno>
#include <cmath>
#include <csignal>
#include <cstring>
#include <deque>
#include <fcntl.h>
#include <fstream>
#include <iterator>
#include <mutex>
#include <poll.h>
#include <random>
#include <sys/eventfd.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <thread>
#include <unistd.h>

#include <nlohmann/json.hpp>

#include "stack.h"

using json = nlohmann::ordered_json;

static const char* const VERSION = "0.3";
static const std::vector<std::string> DATA_RATES = {"SF12BW125", "SF11BW125", "SF10BW125",
                                                    "SF9BW125",  "SF8BW125",  "SF7BW125"};
static const size_t MAX_PAYLOAD[] = {51, 51, 51, 115, 242, 242};
static const int POWER_MIN = 2, POWER_MAX = 14;   // dBm, in steps of 2
static const size_t MAX_LINE = 1024;              // from the mapper, line feed included
static const double MAPPER_GONE = 90, DAY = 86400;

static volatile sig_atomic_t stopping = 0;

double now() {
    timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
}

double airtime(int dr, size_t length) {
    int sf = 12 - dr, low = sf >= 11 ? 2 : 0;
    double symbol = (1 << sf) / 125000.0;
    double n = 8 + std::max(std::ceil((8.0 * length - 4 * sf + 28 + 16) / (4 * (sf - low))) * 5, 0.0);
    return (12.25 + n) * symbol;
}

static int64_t ms(double seconds) { return std::max(0L, std::lround(seconds * 1000)); }

static std::string number(uint64_t value, int digits) {
    char text[17];
    snprintf(text, sizeof text, "%0*llX", digits, (unsigned long long)value);
    return text;
}

static std::string toHex(const std::vector<uint8_t>& data) {
    std::string text;
    for (uint8_t b : data) text += number(b, 2);
    return text;
}

static bool isHex(const std::string& text) {
    return text.size() % 2 == 0 && text.find_first_not_of("0123456789ABCDEF") == std::string::npos;
}

static std::vector<uint8_t> fromHex(const std::string& text) {
    std::vector<uint8_t> data;
    for (size_t i = 0; i < text.size(); i += 2) data.push_back(std::stoi(text.substr(i, 2), nullptr, 16));
    return data;
}

struct Refuse {
    std::string reason, text = {};
    double wait = 0;
};

struct Settings {
    bool adr = false;
    int dr = 5, power = 14;
};

class Program {
public:
    Program(std::string socketPath, std::string stateFile)
        : path(std::move(socketPath)), file(std::move(stateFile)), stack(makeStack()) {
        stack->store = [this](const std::string& n, const std::string& s) {
            std::lock_guard<std::mutex> lock(saving);
            nonces = n;
            session = s;
            write();
        };
        load();
    }

    void run() {
        listen();
        done = eventfd(0, EFD_CLOEXEC);
        while (!stopping) step();
        if (worker.joinable()) worker.join();     // the frame counter must be stored
        unlink(path.c_str());
    }

private:
    struct Operation {
        json id;                                  // null: the node itself
        uint64_t connection = 0;
        bool join = false;
        Uplink uplink;
        bool adr = false;
        double started = 0, expected = 0;         // and when the windows should be closed
        Result result;
        std::string devAddr;
    };
    struct Report {
        double time;
        json message;
    };

    std::string path, file;
    std::unique_ptr<Stack> stack;
    bool radio = false;
    double nextRadio = 0;
    std::mutex saving;

    Settings settings;
    std::optional<Keys> keys;
    std::string nonces, session;
    double allowed = 0;                           // the duty cycle permits a transmission from here on
    bool dutyCycle = true;

    Status status;                                // as of the last moment the stack was idle
    std::unique_ptr<Operation> operation;
    std::thread worker;
    int done = -1;
    double nextJoin = -1, joinSince = -1;         // -1: none
    int joinTries = 0;

    int listener = -1, client = -1;
    uint64_t connection = 0;
    std::string buffer;
    bool skipping = false, greeted = false;
    double seen = 0;
    std::deque<Report> reports;                   // waiting for a mapper

    double started = now();
    std::deque<std::pair<double, double>> frames;  // end and airtime
    std::deque<double> downlinks;
    std::mt19937 random{std::random_device{}()};

    // --- the state file: settings, keys, counters. Readable for this program only. ---

    static std::string boot() {
        std::ifstream in("/proc/sys/kernel/random/boot_id");
        std::string id;
        in >> id;
        return id;
    }

    void load() {
        std::ifstream in(file);
        if (!in) return;
        json j = json::parse(in, nullptr, false);
        // Never go on without the counters when there were some: they would be used twice
        if (!j.is_object()) throw std::runtime_error(file + " is damaged; remove it to start anew");
        settings.adr = j.value("adr", false);
        settings.dr = j.value("dr", 5);
        settings.power = j.value("power", 14);
        nonces = j.value("nonces", "");
        session = j.value("session", "");
        if (j.contains("keys")) {
            const json& k = j["keys"];
            Keys n;
            n.devEui = std::stoull(k.at("dev_eui").get<std::string>(), nullptr, 16);
            n.joinEui = std::stoull(k.at("join_eui").get<std::string>(), nullptr, 16);
            setKey(n.appKey, k.at("app_key"));
            if ((n.hasNwkKey = k.contains("nwk_key"))) setKey(n.nwkKey, k["nwk_key"]);
            keys = n;
        }
        // The clock is only valid within one boot
        if (j.value("boot", "") == boot()) allowed = j.value("allowed", 0.0);
    }

    static void setKey(uint8_t* key, const std::string& text) {
        std::vector<uint8_t> b = fromHex(text);
        if (b.size() != 16) throw std::runtime_error("a key in the state file is damaged");
        std::copy(b.begin(), b.end(), key);
    }

    void save() {
        std::lock_guard<std::mutex> lock(saving);
        write();
    }

    void write() {
        json j = {{"adr", settings.adr}, {"dr", settings.dr}, {"power", settings.power}, {"nonces", nonces},
                  {"session", session}, {"boot", boot()}, {"allowed", allowed}};
        if (keys) {
            j["keys"] = {{"dev_eui", number(keys->devEui, 16)}, {"join_eui", number(keys->joinEui, 16)},
                         {"app_key", toHex({keys->appKey, keys->appKey + 16})}};
            if (keys->hasNwkKey) j["keys"]["nwk_key"] = toHex({keys->nwkKey, keys->nwkKey + 16});
        }
        std::string text = j.dump(), temporary = file + ".new";
        int fd = open(temporary.c_str(), O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
        bool ok = fd >= 0 && ::write(fd, text.data(), text.size()) == ssize_t(text.size()) && fsync(fd) == 0;
        if (fd >= 0) close(fd);
        if (!ok || rename(temporary.c_str(), file.c_str()) != 0)
            fprintf(stderr, "cannot write %s: %s\n", file.c_str(), strerror(errno));
    }

    // --- joins and uplinks ---

    double wait() { return dutyCycle ? std::max(0.0, allowed - now()) : 0; }

    void begin(std::unique_ptr<Operation> o) {
        operation = std::move(o);
        operation->started = now();
        operation->connection = connection;
        if (worker.joinable()) worker.join();
        worker = std::thread([this, op = operation.get()] {
            op->result = op->join ? stack->join(*op->uplink.dr, *op->uplink.power) : stack->send(op->uplink);
            uint64_t one = 1;
            if (::write(done, &one, sizeof one) < 0) perror("eventfd");
        });
    }

    void startJoin(const json& id) {
        double t = now();
        if (joinSince < 0) {
            joinSince = t;
            joinTries = 0;
        }
        auto o = std::make_unique<Operation>();
        o->join = true;
        o->id = id;
        o->uplink.dr = 5 - joinTries++ % 6;
        o->uplink.power = POWER_MAX;
        // LoRaWAN: 1 % airtime for joins in the first hour, then 0.1 %, after eleven hours 0.01 %
        double age = t - joinSince, air = airtime(*o->uplink.dr, 23);
        double pause = std::max(15.0, air * (age < 3600 ? 100 : age < 39600 ? 1000 : 10000));
        nextJoin = t + pause * std::uniform_real_distribution<>(1, 1.2)(random);
        o->expected = t + air + 7;
        status.joined = false;
        status.fcnt.reset();
        status.fcntDown.reset();
        begin(std::move(o));
        writeState();
    }

    void finish() {
        uint64_t count;
        if (read(done, &count, sizeof count) < 0) return;
        worker.join();
        std::unique_ptr<Operation> o = std::move(operation);
        const Result& r = o->result;
        status = stack->status();
        bool here = o->connection == connection && client >= 0;
        if (!r.error.empty()) fprintf(stderr, "%s\n", r.error.c_str());
        if (!r.reason.empty()) {
            fprintf(stderr, "not sent: %s %s\n", r.reason.c_str(), r.text.c_str());
            if (here && !o->id.is_null()) refused(o->id, {r.reason, r.text});
            if (!status.joined && nextJoin < 0) nextJoin = now();
            if (r.reason == "radio") radio = false;       // start the chip anew
        } else {
            frames.push_back({r.end, r.air});
            // Counted while the limit is off, too; it is a limit per hour
            allowed = std::min(std::max(allowed, r.end - r.air) + r.air / status.dutyLimit, now() + 3600);
            save();
            // The state at the uplink: before what the downlink changed
            Status before = status;
            before.dr = r.dr;
            before.power = r.power;
            before.fcntDown = o->join ? std::nullopt : lastDown;
            json m = {{"type", "sent"}, {"kind", o->join ? "join" : "data"}};
            if (here && !o->id.is_null()) m["id"] = o->id;
            if (!o->join) {
                m["dev_addr"] = o->devAddr;
                m["fcnt"] = r.fcnt;
                m["confirmed"] = o->uplink.confirmed;
                m["port"] = o->uplink.port;
                m["payload"] = toHex(o->uplink.payload);
                before.fcnt = r.fcnt;
                before.joined = true;
            }
            m["data_rate"] = rate(r.dr);
            m["airtime_ms"] = ms(r.air);
            m["power_dbm"] = r.power;
            if (r.frequency) m["frequency_hz"] = *r.frequency;
            if (r.transmissions > 1) m["transmissions"] = r.transmissions;
            m["state"] = radioState(before, o->join ? "joining" : "joined", o->adr, true);
            report(r.end, std::move(m));
            if (r.downlink) received(*o, *r.downlink);
            if (o->join) {
                fprintf(stderr, "join: %s\n", status.joined ? "accepted" : "no answer");
                if (status.joined) nextJoin = joinSince = -1;
            } else {
                fprintf(stderr, "uplink %u: %s\n", r.fcnt, r.downlink ? "answered" : "no answer");
                if (!status.joined) nextJoin = now();     // the stack has given up the session
            }
        }
        if (r.broken) radio = false;
        lastDown = status.fcntDown;
        writeState();
    }
    std::optional<uint32_t> lastDown;

    void received(const Operation& o, const Downlink& d) {
        downlinks.push_back(d.end);
        json m = {{"type", "received"}, {"kind", o.join ? "join" : "data"}, {"rssi_dbm", d.rssi}, {"snr_db", d.snr}};
        if (d.window) m["window"] = d.window;
        if (d.dr && *d.dr < int(DATA_RATES.size())) m["data_rate"] = rate(*d.dr);
        if (d.frequency) m["frequency_hz"] = *d.frequency;
        if (o.join) {
            m["dev_addr"] = number(status.devAddr, 8);
        } else {
            m["fcnt"] = d.fcnt;
            m["fcnt_up"] = o.result.fcnt;
            if (d.port) {
                m["port"] = d.port;
                m["payload"] = toHex(d.payload);
            }
            if (d.ack) m["ack"] = true;
            if (d.confirmed) m["confirmed"] = true;
            if (d.pending) m["pending"] = true;
        }
        m["state"] = radioState(status, status.joined ? "joined" : "not_joined", o.adr, false);
        report(d.end, std::move(m));
        if (d.linkCheck)
            report(-1, {{"type", "link_check"}, {"fcnt_up", o.result.fcnt}, {"margin_db", d.linkCheck->first},
                        {"gateways", d.linkCheck->second}});
    }

    // --- messages to the mapper ---

    static std::string rate(int dr) { return DATA_RATES.at(std::clamp(dr, 0, 5)); }

    void send(const json& message) {
        if (client < 0) return;
        std::string line = message.dump() + "\n";
        for (size_t sent = 0; sent < line.size();) {
            ssize_t n = ::send(client, line.data() + sent, line.size() - sent, MSG_NOSIGNAL);
            if (n <= 0) return dropClient("cannot write");
            sent += n;
        }
    }

    /* An event; kept with its time until a mapper has said hello. Time -1: without an age. */
    void report(double time, json message) {
        reports.push_back({time, std::move(message)});
        if (reports.size() > 500) reports.pop_front();
        flush();
    }

    void flush() {
        while (client >= 0 && greeted && !reports.empty()) {
            Report r = reports.front();
            if (r.time >= 0) r.message["age_ms"] = ms(now() - r.time);
            send(r.message);
            if (client >= 0) reports.pop_front();
        }
    }

    void refused(const json& id, const Refuse& r) {
        json m = {{"type", "refused"}, {"reason", r.reason}};
        if (!id.is_null()) m["id"] = id;
        if (!r.text.empty()) m["text"] = r.text.substr(0, 100);
        if (r.wait > 0) m["wait_ms"] = ms(r.wait);
        send(m);
    }

    /* atUplink: the values of that uplink; else what the next one would use. */
    json radioState(const Status& s, const std::string& join, bool adr, bool atUplink) {
        double t = now(), over = std::min(DAY, t - started), air = 0;
        while (!frames.empty() && frames.front().first < t - DAY) frames.pop_front();
        while (!downlinks.empty() && downlinks.front() < t - DAY) downlinks.pop_front();
        for (auto& f : frames) air += f.second;
        json j = {{"join", join}};
        if (s.joined) j["dev_addr"] = number(s.devAddr, 8);
        if (s.fcnt) j["fcnt"] = *s.fcnt;
        if (s.fcntDown) j["fcnt_down"] = *s.fcntDown;
        j["adr"] = atUplink ? adr : settings.adr;
        bool stackValues = atUplink || settings.adr;
        j["data_rate"] = rate(stackValues ? s.dr : settings.dr);
        j["power_dbm"] = stackValues ? s.power : settings.power;
        j["duty_cycle"] = dutyCycle;
        j["airtime_ms"] = ms(air);
        j["downlinks"] = downlinks.size();
        j["over_s"] = int(over);
        return j;
    }

    void writeHello() {
        json m = {{"type", "hello"}, {"version", VERSION}};
        if (keys) m["dev_eui"] = number(keys->devEui, 16);
        m["region"] = "EU868";
        m["can"] = {"send", "data_rate", "power", "frequency", "confirmed", "link_check", "commission", "join", "snr"};
        m["settable"] = {"adr", "data_rate", "power_dbm", "duty_cycle"};
        m["data_rates"] = DATA_RATES;
        m["power_min_dbm"] = POWER_MIN;
        m["power_max_dbm"] = POWER_MAX;
        m["program"] = "things-mapper-dragino 0.2";
        m["stack"] = stack->name();
        m["radio"] = stack->radio();
        send(m);
        writeState();
        writeSettings(nullptr);
    }

    void writeState() {
        if (!greeted) return;
        bool joining = operation && operation->join;
        json m = {{"type", "state"}, {"busy", operation != nullptr}};
        m.update(radioState(status, status.joined ? "joined" : joining ? "joining" : "not_joined", false, false));
        if (!operation) m["wait_ms"] = ms(wait());
        if (status.joined) m["frequencies_hz"] = status.frequencies;
        send(m);
    }

    void writeSettings(const json& id) {
        json m = {{"type", "settings"}, {"keys", keys.has_value()}, {"region", "EU868"}, {"adr", settings.adr},
                  {"data_rate", rate(settings.dr)}, {"power_dbm", settings.power}, {"duty_cycle", dutyCycle}};
        if (!id.is_null()) m["id"] = id;
        if (keys) m["join_eui"] = number(keys->joinEui, 16);
        send(m);
    }

    // --- messages from the mapper ---

    void handle(const std::string& line) {
        json id;
        try {
            json m = json::parse(line, nullptr, false);
            if (!m.is_object() || !m.contains("type") || !m["type"].is_string())
                throw Refuse{"unreadable", "no JSON object with a type"};
            std::string type = m["type"];
            if (type == "hello") {                // whatever version it names
                greeted = true;
                writeHello();
                flush();
                return;
            }
            if (type != "send" && type != "commission" && type != "configure" && type != "join") return;
            if (!m.contains("id") || !m["id"].is_number_unsigned() || m["id"] == 0)
                throw Refuse{"unreadable", "id is missing or wrong"};
            id = m["id"];
            greeted = true;
            if (type == "send") onSend(m);
            else if (type == "commission") onCommission(m);
            else if (type == "configure") onConfigure(m);
            else onJoin(m);
        } catch (const Refuse& r) {
            fprintf(stderr, "refused: %s %s\n", r.reason.c_str(), r.text.c_str());
            refused(id, r);
        }
    }

    static bool flag(const json& m, const char* name, bool otherwise) {
        if (!m.contains(name)) return otherwise;
        if (!m[name].is_boolean()) throw Refuse{"not_possible", std::string(name) + " has the wrong type"};
        return m[name];
    }

    static std::optional<int> dataRate(const json& m) {
        if (!m.contains("data_rate")) return {};
        for (size_t i = 0; i < DATA_RATES.size(); i++)
            if (m["data_rate"] == DATA_RATES[i]) return i;
        throw Refuse{"not_possible", "unknown data_rate"};
    }

    static std::optional<int> power(const json& m) {
        if (!m.contains("power_dbm")) return {};
        if (!m["power_dbm"].is_number()) throw Refuse{"not_possible", "power_dbm has the wrong type"};
        double p = m["power_dbm"];
        if (!(p >= POWER_MIN && p <= POWER_MAX)) throw Refuse{"not_possible", "power_dbm out of range"};
        return int(p / 2) * 2;                    // the next lower step
    }

    static std::string hexadecimal(const json& m, const char* name, size_t digits) {
        if (!m[name].is_string() || m[name].get<std::string>().size() != digits || !isHex(m[name]))
            throw Refuse{"not_possible", std::string(name) + " is not " + std::to_string(digits) + " hexadecimal digits"};
        return m[name];
    }

    void ready() {
        if (!radio && !operation) throw Refuse{"radio", "the radio does not answer"};
        if (operation) throw Refuse{"busy", "", std::max(1.0, operation->expected - now())};
    }

    void onSend(const json& m) {
        bool own = flag(m, "own_position", false);
        if (own == m.contains("payload")) throw Refuse{"unreadable", "either payload or own_position"};
        if (own) throw Refuse{"not_possible", "the GPS belongs to the mapper"};
        if (!m.contains("port")) throw Refuse{"unreadable", "port is missing"};
        if (!m["payload"].is_string() || !isHex(m["payload"])) throw Refuse{"not_possible", "payload is not hexadecimal"};
        if (!m["port"].is_number_unsigned() || m["port"] < 1 || m["port"] > 223)
            throw Refuse{"not_possible", "port is not 1 to 223"};
        auto o = std::make_unique<Operation>();
        o->id = m["id"];
        Uplink& u = o->uplink;
        u.payload = fromHex(m["payload"]);
        u.port = m["port"];
        u.dr = dataRate(m);
        u.power = power(m);
        if (m.contains("frequency_hz")) {
            if (!m["frequency_hz"].is_number_unsigned()) throw Refuse{"not_possible", "frequency_hz has the wrong type"};
            uint64_t hz = m["frequency_hz"];
            u.frequency = hz > UINT32_MAX ? 0 : hz;  // 0 is never in the list
        }
        u.confirmed = flag(m, "confirmed", false);
        u.linkCheck = flag(m, "link_check", false);
        o->adr = settings.adr && !u.dr && !u.power;
        if (!o->adr) {
            u.dr = u.dr.value_or(settings.dr);
            u.power = u.power.value_or(settings.power);
        }
        if (u.payload.size() > MAX_PAYLOAD[u.dr.value_or(5)]) throw Refuse{"not_possible", "payload too long for the data rate"};
        ready();
        if (!status.joined) throw Refuse{"not_joined"};
        const auto& f = status.frequencies;
        if (u.frequency && std::find(f.begin(), f.end(), *u.frequency) == f.end())
            throw Refuse{"not_possible", "the network does not allow this channel now"};
        if (wait() > 0) throw Refuse{"limit", "duty cycle", wait()};
        o->devAddr = number(status.devAddr, 8);
        o->expected = now() + airtime(u.dr.value_or(status.dr), 13 + u.payload.size()) + status.rxDelay + 2;
        begin(std::move(o));
    }

    void onJoin(const json& m) {
        ready();
        if (!keys) throw Refuse{"no_keys"};
        if (joinSince >= 0 && nextJoin > now()) throw Refuse{"limit", "waiting time between joins", nextJoin - now()};
        if (wait() > 0) throw Refuse{"limit", "duty cycle", wait()};
        startJoin(m["id"]);
    }

    void onConfigure(const json& m) {
        std::optional<int> dr = dataRate(m), dbm = power(m);
        bool adr = flag(m, "adr", settings.adr), duty = flag(m, "duty_cycle", dutyCycle);
        for (const char* name : {"region", "sub_band"})
            if (m.contains(name)) throw Refuse{"not_possible", std::string(name) + " cannot be changed"};
        {
            std::lock_guard<std::mutex> lock(saving);
            settings.adr = adr;
            if (dr) settings.dr = *dr;
            if (dbm) settings.power = *dbm;
            write();
        }
        dutyCycle = duty;
        writeSettings(m["id"]);
    }

    void onCommission(const json& m) {
        for (const char* name : {"join_eui", "app_key"})
            if (!m.contains(name)) throw Refuse{"unreadable", std::string(name) + " is missing"};
        Keys k;
        k.joinEui = std::stoull(hexadecimal(m, "join_eui", 16), nullptr, 16);
        setKey(k.appKey, hexadecimal(m, "app_key", 32));
        if ((k.hasNwkKey = m.contains("nwk_key"))) setKey(k.nwkKey, hexadecimal(m, "nwk_key", 32));
        if (m.contains("dev_eui")) k.devEui = std::stoull(hexadecimal(m, "dev_eui", 16), nullptr, 16);
        else if (keys) k.devEui = keys->devEui;
        else throw Refuse{"not_possible", "dev_eui is needed: this radio has none"};
        ready();
        bool sameKeys = keys && keys->devEui == k.devEui && keys->joinEui == k.joinEui && keys->hasNwkKey == k.hasNwkKey &&
                        !memcmp(keys->appKey, k.appKey, 16) && !memcmp(keys->nwkKey, k.nwkKey, 16);
        {
            std::lock_guard<std::mutex> lock(saving);
            keys = k;
            session.clear();
            if (!sameKeys) nonces.clear();        // else the join counter goes on
            write();
        }
        stack->setKeys(k, nonces, "");
        status = stack->status();
        lastDown.reset();
        joinSince = -1;
        nextJoin = now();
        fprintf(stderr, "commissioned\n");
        writeSettings(m["id"]);
    }

    // --- connections and the main loop ---

    void dropClient(const char* why) {
        fprintf(stderr, "mapper gone: %s\n", why);
        close(client);
        client = -1;
        greeted = false;
        dutyCycle = true;
    }

    void acceptClient() {
        int fd = accept4(listener, nullptr, nullptr, SOCK_CLOEXEC);
        if (fd < 0) return;
        if (client >= 0) {
            close(fd);
            fprintf(stderr, "a second mapper was turned away\n");
            return;
        }
        timeval two = {2, 0};
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &two, sizeof two);
        client = fd;
        connection++;
        buffer.clear();
        skipping = false;
        seen = now();
        fprintf(stderr, "mapper connected\n");
    }

    void readClient() {
        char data[4096];
        ssize_t n = recv(client, data, sizeof data, 0);
        if (n <= 0) return dropClient("closed");
        buffer.append(data, n);
        uint64_t current = connection;
        for (size_t end; client >= 0 && connection == current && (end = buffer.find('\n')) != std::string::npos;) {
            std::string line = buffer.substr(0, end);
            buffer.erase(0, end + 1);
            seen = now();
            if (skipping || line.size() + 1 > MAX_LINE) {
                skipping = false;
                fprintf(stderr, "a line that is too long was dropped\n");
            } else if (line.find_first_not_of(" \t\r") != std::string::npos) {
                handle(line);
            }
        }
        if (buffer.size() >= MAX_LINE) {
            buffer.clear();
            skipping = true;
        }
    }

    void startRadio() {
        nextRadio = now() + 10;
        std::string error = stack->begin();
        if (!error.empty()) {
            fprintf(stderr, "%s\n", error.c_str());
            return;
        }
        radio = true;
        if (keys) {
            stack->setKeys(*keys, nonces, session);
            status = stack->status();
            lastDown = status.fcntDown;
            if (!status.joined) nextJoin = now();
        }
        fprintf(stderr, "%s on %s, %s\n", stack->name().c_str(), stack->radio().c_str(),
                status.joined ? "session goes on" : keys ? "not joined" : "no keys");
        if (greeted) writeHello();                // the node has restarted
    }

    void step() {
        if (!radio && !operation && now() >= nextRadio) startRadio();
        if (radio && keys && !operation && !status.joined && nextJoin >= 0 && now() >= nextJoin && wait() <= 0) startJoin(nullptr);
        if (client >= 0 && now() - seen > MAPPER_GONE) dropClient("silent");
        pollfd p[] = {{listener, POLLIN, 0}, {done, POLLIN, 0}, {client, POLLIN, 0}};
        if (poll(p, 3, 1000) <= 0) return;
        if (p[1].revents) finish();
        if (client >= 0 && p[2].revents) readClient();
        if (p[0].revents) acceptClient();
    }

    void listen() {
        sockaddr_un a = {};
        a.sun_family = AF_UNIX;
        if (path.size() >= sizeof a.sun_path) throw std::runtime_error("the socket path is too long");
        strcpy(a.sun_path, path.c_str());
        listener = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
        if (connect(listener, (sockaddr*)&a, sizeof a) == 0) throw std::runtime_error(path + " is in use: a node program is running already");
        if (errno == ECONNREFUSED) unlink(path.c_str());   // left behind
        close(listener);
        listener = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
        mode_t old = umask(0117);                 // the socket gets mode 0660
        int result = bind(listener, (sockaddr*)&a, sizeof a);
        umask(old);
        if (result != 0 || ::listen(listener, 4) != 0) throw std::runtime_error("cannot listen on " + path + ": " + strerror(errno));
    }
};

int main(int argc, char** argv) {
    std::string path = "/run/things-mapper-node-dragino/node.sock", state = "/var/lib/things-mapper-node-dragino/state.json";
    for (int i = 1; i < argc; i += 2) {
        std::string option = argv[i];
        if (i + 1 < argc && option == "--socket") path = argv[i + 1];
        else if (i + 1 < argc && option == "--state") state = argv[i + 1];
        else {
            fprintf(stderr, "usage: %s [--socket PATH] [--state FILE]\n", argv[0]);
            return 2;
        }
    }
    struct sigaction action = {};
    action.sa_handler = [](int) { stopping = 1; };
    sigaction(SIGTERM, &action, nullptr);
    sigaction(SIGINT, &action, nullptr);
    try {
        Program(path, state).run();
    } catch (const std::exception& e) {
        fprintf(stderr, "%s\n", e.what());
        return 1;
    }
    return 0;
}
