#include "record.h"

#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace fs = std::filesystem;

namespace {

using mfos::json;
using mfos::timestamp;

const json fixed_settings = {
    {"backend", "fixed"}, {"clock", "virtual_ms"}, {"start_ms", 0},
    {"calls_per_request", 1}, {"operations_enabled", false},
    {"model", "not_applicable"}, {"template", "not_applicable"}, {"gpu", "not_applicable"},
    {"sampler", "not_applicable"}, {"cache", "not_applicable"}, {"tokens", "not_applicable"},
};

static json settings_for(const json & script) {
    json settings = fixed_settings;
    if (script.contains("lookup")) {
        mfos::configure_lookup(settings);
    }
    if (script.contains("reservation")) {
        settings["operations_enabled"] = true;
        settings["reservation"] = {
            {"id", "R"}, {"operations", {"reserve", "cancel"}}, {"on_omission", "keep"},
            {"on_fire", "consume_before_assembly"}, {"retry", false}, {"simultaneous_user", "unsupported"},
            {"answered", "normal_nonblank_body_with_no_operation_or_accepted_operation"},
            {"history", "retain_answer_and_user_if_present"}, {"operation_history", "events_only"},
            {"attach_ledger", false}, {"inference_state", "not_applicable"},
            {"lookup_available", false}, {"lookup", "not_applicable"}, {"lookup_result", "not_applicable"},
        };
    }
    return settings;
}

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

static mfos::response present(const mfos::response & reply, const mfos::observer & observe) {
    observe("input_evaluated", {{"status", "not_applicable"}, {"inference_state", "not_applicable"}});
    return reply;
}

static void simulate(const json & script, const mfos::event_sink & sink) {
    if (script.size() != 3 + script.count("reservation") + script.count("lookup") ||
        !script.at("history").is_array() || !script.at("turns").is_array()) {
        throw std::invalid_argument("invalid fixed scenario");
    }
    const auto until_ms = timestamp(script.at("until_ms"));
    std::optional<mfos::lookup_probe> lookup;
    if (script.contains("lookup")) {
        lookup = mfos::read_lookup(script.at("lookup"));
    }
    std::optional<mfos::reservation_probe> probe;
    if (script.contains("reservation")) {
        const auto & spec = script.at("reservation");
        if (spec.size() != 3) {
            throw std::invalid_argument("expected check_ms, history_phrase and either reply or fail_assembly");
        }
        probe = mfos::reservation_probe{timestamp(spec.at("check_ms")), spec.at("history_phrase").get<std::string>(), {}};
        if (!spec.value("fail_assembly", false)) {
            probe->resume = [reply = fixed_reply(spec.at("reply"))](const std::vector<json> &, const mfos::observer & observe) {
                return present(reply, observe);
            };
        }
    }
    std::vector<mfos::turn> turns;
    std::vector<mfos::response> replies;
    for (const auto & item : script.at("turns")) {
        if (item.size() != 3 + (lookup ? item.count("followup") : 0)) {
            throw std::invalid_argument("expected at_ms, text and either reply or fail_assembly");
        }
        const bool fail = item.value("fail_assembly", false);
        turns.push_back({timestamp(item.at("at_ms")), item.at("text").get<std::string>(), fail});
        if (!fail) {
            replies.push_back(fixed_reply(item.at("reply")));
            if (lookup && item.contains("followup")) {
                replies.push_back(fixed_reply(item.at("followup")));
            }
        }
    }

    size_t next = 0;
    auto generate = [&](const std::vector<json> &, const mfos::observer & observe) {
        if (next == replies.size()) {
            throw std::invalid_argument("an accepted lookup requires a fixed followup");
        }
        return present(replies.at(next++), observe);
    };
    mfos::run_session(script.at("history"), turns, until_ms, generate, sink, nullptr,
                      probe ? &*probe : nullptr, lookup ? &*lookup : nullptr);
}

static int version_for(const json & script) {
    return script.contains("lookup") ? 5 : script.contains("reservation") ? 4 : 1;
}

static void check_manifest(const json & run) {
    const auto id = run.at("run_id").get<std::string>();
    const auto & build = run.at("build");
    const auto & script = run.at("scenario");
    if (run.size() != 6 || run.at("schema_version").dump() != std::to_string(version_for(script)) ||
        run.at("settings").dump() != settings_for(script).dump() ||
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
    const auto recorded = run.at("build").at("sources_sha256").get<std::string>();
    std::cout << "recorded_sources_sha256=" << recorded << " replay_sources_sha256=" << MFOS_SOURCES
              << " sources_match=" << (recorded == MFOS_SOURCES ? "true" : "false") << '\n';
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
            const int version = version_for(scenario);
            counts = mfos::capture(argv[3], version, settings_for(scenario), scenario, [&](const mfos::event_sink & sink) {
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
