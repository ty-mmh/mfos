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

// Reject ambiguous objects and trailing bytes, including in embedded operation requests.
json parse_json(const std::string & text);

// History is imported before virtual time zero. Only new user turns can activate the backend.
void run_session(const json & history, const std::vector<turn> & turns, int64_t until_ms,
                 const backend & generate, const event_sink & record, const json & model_load = nullptr);

} // namespace mfos
