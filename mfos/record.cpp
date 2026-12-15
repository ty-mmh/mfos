#include "record.h"

#include <fstream>
#include <limits>
#include <random>
#include <sstream>
#include <stdexcept>

namespace fs = std::filesystem;

namespace mfos {

json read_json(const fs::path & path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        throw std::runtime_error("cannot open " + path.string());
    }
    std::ostringstream text;
    text << in.rdbuf();
    if (!text) {
        throw std::runtime_error("cannot read " + path.string());
    }
    return mfos::parse_json(text.str());
}

int64_t timestamp(const json & value) {
    if (!value.is_number_integer() || value < 0 ||
        (value.is_number_unsigned() && value.get<uint64_t>() > uint64_t(std::numeric_limits<int64_t>::max()))) {
        throw std::invalid_argument("expected non-negative integer milliseconds");
    }
    return value.get<int64_t>();
}

json capture(const fs::path & dir, int version, const json & settings, const json & scenario,
             const std::function<void(const event_sink &)> & run_session) {
    std::random_device random;
    const std::string id = "run-" + std::to_string(random()) + "-" + std::to_string(random());
    const json run = {
        {"schema_version", version}, {"run_id", id}, {"session_id", id + "-s1"},
        {"build", {{"revision", MFOS_REVISION}, {"sources_sha256", MFOS_SOURCES},
                   {"compiler", MFOS_COMPILER}, {"platform", MFOS_PLATFORM}}},
        {"settings", settings}, {"scenario", scenario},
    };
    if (!fs::create_directory(dir)) {
        throw std::runtime_error("output directory already exists");
    }
    std::ofstream manifest;
    manifest.exceptions(std::ios::failbit | std::ios::badbit);
    manifest.open(dir / "run.json", std::ios::binary);
    manifest << run.dump(2) << '\n';
    manifest.close();

    std::ofstream events;
    events.exceptions(std::ios::failbit | std::ios::badbit);
    events.open(dir / "events.jsonl", std::ios::binary);
    json counts;
    run_session([&](json event) {
        event["run_id"] = id;
        event["session_id"] = run.at("session_id");
        events << event.dump() << '\n';
        events.flush();
        if (event.at("type") == "session_ended") {
            counts = event.at("counts");
        }
    });
    events.close();
    return counts;
}

} // namespace mfos
