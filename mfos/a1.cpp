#include "record.h"

#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace fs = std::filesystem;

namespace {

using mfos::json;
using mfos::timestamp;

const json settings = {
    {"backend", "fixed"}, {"clock", "virtual_ms"}, {"start_ms", 0},
    {"calls_per_request", 1}, {"operations_enabled", false},
    {"model", "not_applicable"}, {"template", "not_applicable"}, {"gpu", "not_applicable"},
    {"sampler", "not_applicable"}, {"cache", "not_applicable"}, {"tokens", "not_applicable"},
};

static mfos::response fixed_reply(const json & item) {
    mfos::response reply{
        "fixture", "fixed", item.at("text").get<std::string>(), item.at("end").get<std::string>(),
        std::nullopt, "fixed_reply",
    };
    if (reply.end != "normal" && reply.end != "token_limit" &&
        reply.end != "host_stop" && reply.end != "inference_error") {
        throw std::invalid_argument("unknown fixed end reason");
    }
    if (item.contains("operation")) {
        reply.operation = item.at("operation").get<std::string>();
    }
    if (item.size() != (reply.operation ? 3u : 2u)) {
        throw std::invalid_argument("unexpected fixed reply field");
    }
    return reply;
}

static void simulate(const json & script, const mfos::event_sink & sink) {
    if (script.size() != 3 || !script.at("history").is_array() || !script.at("turns").is_array()) {
        throw std::invalid_argument("expected history, turns and until_ms");
    }
    const auto until_ms = timestamp(script.at("until_ms"));
    std::vector<mfos::turn> turns;
    std::vector<mfos::response> replies;
    for (const auto & item : script.at("turns")) {
        if (item.size() != 3) {
            throw std::invalid_argument("expected at_ms, text and either reply or fail_assembly");
        }
        const bool fail = item.value("fail_assembly", false);
        turns.push_back({timestamp(item.at("at_ms")), item.at("text").get<std::string>(), fail});
        if (!fail) {
            replies.push_back(fixed_reply(item.at("reply")));
        }
    }

    size_t next = 0;
    auto generate = [&](const std::vector<json> &, const mfos::observer & observe) {
        observe("input_evaluated", {{"status", "not_applicable"}, {"inference_state", "not_applicable"}});
        return replies.at(next++);
    };
    mfos::run_session(script.at("history"), turns, until_ms, generate, sink);
}

static void check_manifest(const json & run) {
    const auto id = run.at("run_id").get<std::string>();
    const auto & build = run.at("build");
    if (run.size() != 6 || run.at("schema_version").dump() != "1" || run.at("settings").dump() != settings.dump() ||
        id.empty() || run.at("session_id") != id + "-s1" || build.size() != 4) {
        throw std::invalid_argument("unsupported or inconsistent run manifest");
    }
    for (const char * key : {"revision", "compiler", "platform", "sources_sha256"}) {
        if (!build.at(key).is_string() || build.at(key) == "") {
            throw std::invalid_argument("missing build information");
        }
    }
    const auto digest = build.at("sources_sha256").get<std::string>();
    if (digest.size() != 64 || digest.find_first_not_of("0123456789abcdef") != std::string::npos) {
        throw std::invalid_argument("invalid source digest");
    }
}

static json replay(const fs::path & dir) {
    const auto run = mfos::read_json(dir / "run.json");
    check_manifest(run);
    std::ifstream events(dir / "events.jsonl", std::ios::binary);
    if (!events) {
        throw std::runtime_error("cannot open events.jsonl");
    }
    json counts;
    simulate(run.at("scenario"), [&](json expected) {
        expected["run_id"] = run.at("run_id");
        expected["session_id"] = run.at("session_id");
        std::string line;
        const std::string where = "events.jsonl line " + expected.at("seq").dump();
        if (!std::getline(events, line)) {
            throw std::runtime_error(where + " missing");
        }
        json actual;
        try {
            actual = mfos::parse_json(line);
        } catch (const std::invalid_argument & e) {
            throw std::runtime_error(where + ": " + e.what());
        }
        // Compare canonical JSON, including integer types, without depending on whitespace or key order.
        if (actual.dump() != expected.dump()) {
            throw std::runtime_error(where + " does not match " + expected.at("type").get<std::string>());
        }
        if (expected.at("type") == "session_ended") {
            counts = expected.at("counts");
        }
    });
    if (events.peek() != std::char_traits<char>::eof() || events.bad()) {
        throw std::runtime_error("unexpected data or read error after session_ended");
    }
    return counts;
}

} // namespace

int main(int argc, char ** argv) {
    try {
        json counts;
        if (argc == 4 && std::string(argv[1]) == "run") {
            const auto scenario = mfos::read_json(argv[2]);
            counts = mfos::capture(argv[3], 1, settings, scenario, [&](const mfos::event_sink & sink) {
                simulate(scenario, sink);
            });
        } else if (argc == 3 && std::string(argv[1]) == "replay") {
            counts = replay(argv[2]);
        } else {
            std::cerr << "usage: mfos-a1 run SCENARIO.json NEW_DIR | mfos-a1 replay DIR\n";
            return 2;
        }
        std::cout << argv[1] << " OK " << counts.dump() << '\n';
        return 0;
    } catch (const std::exception & e) {
        std::cerr << "mfos-a1: " << e.what() << '\n';
        return 1;
    }
}
