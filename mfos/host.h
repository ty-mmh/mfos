#pragma once

#include <nlohmann/json.hpp>

#include <cstdint>
#include <functional>
#include <optional>
#include <string>
#include <vector>

namespace mfos {

using json = nlohmann::json;

struct turn {
    int64_t at_ms;
    std::string text;
    bool fail_assembly;
};

struct response {
    std::string author;
    std::string origin;
    std::string text;
    std::string end;
    std::optional<std::string> operation;
    json evidence;
    bool presented = true;
    bool generated = true;
};

using observer = std::function<void(const char * type, const json & data)>;
using backend = std::function<response(const std::vector<json> & messages, const observer & observe)>;
using event_sink = std::function<void(const json & event)>;

// The checkpoint is observed even when no request to reserve R was made.
struct reservation_probe {
    int64_t check_ms;
    std::string history_phrase;
    backend resume; // Empty to inject assembly failure on firing.
};

// A5 serves one synthetic record and permits one continuation of the same request.
struct lookup_probe {
    bool allow;
    bool show_result;
    std::string location;
    json valid_at_ms;
};

lookup_probe read_lookup(const json & spec);
json lookup_tools();
void configure_lookup(json & settings);

// Reject ambiguous objects and trailing bytes, including in embedded operation requests.
json parse_json(const std::string & text);

// History is imported before virtual time zero. Reservations require the fixed backend.
void run_session(const json & history, const std::vector<turn> & turns, int64_t until_ms,
                 const backend & generate, const event_sink & record, const json & model_load = nullptr,
                 const reservation_probe * probe = nullptr, const lookup_probe * lookup = nullptr);

} // namespace mfos
