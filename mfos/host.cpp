#include "host.h"

#include <algorithm>
#include <map>
#include <set>
#include <stdexcept>

namespace mfos {

json parse_json(const std::string & text) {
    if (text.find('\0') != std::string::npos) {
        throw std::invalid_argument("NUL in JSON");
    }
    std::vector<std::set<std::string>> keys;
    auto check = [&](int depth, json::parse_event_t event, json & value) {
        if (depth > 32) {
            throw std::invalid_argument("JSON nesting too deep");
        }
        if (event == json::parse_event_t::object_start) {
            keys.emplace_back();
        } else if (event == json::parse_event_t::object_end) {
            keys.pop_back();
        } else if (event == json::parse_event_t::key && !keys.back().insert(value.get<std::string>()).second) {
            throw std::invalid_argument("duplicate JSON key");
        }
        return true;
    };
    auto result = json::parse(text, check, false);
    if (result.is_discarded()) {
        throw std::invalid_argument("invalid JSON");
    }
    return result;
}

static bool valid_operation(const std::string & raw) {
    try {
        const auto op = parse_json(raw);
        return op.is_object() && op.size() == 2 &&
               op.contains("name") && op.at("name").is_string() && op.at("name") != "" &&
               op.contains("arguments") && op.at("arguments").is_object();
    } catch (const std::invalid_argument &) {
        return false;
    }
}

static json inspect_operation(const response & output) {
    std::string parse = "absent";
    if (output.operation) {
        parse = "skipped";
        if (output.end == "normal") {
            parse = valid_operation(*output.operation) ? "valid" : "invalid";
        }
    }
    // No operation is enabled in A1, including syntactically valid requests.
    return {
        {"requested", output.operation.has_value()}, {"parse", parse},
        {"decision", output.operation ? "denied" : "none"}, {"executed", false},
    };
}

static void import_message(std::vector<json> & messages, const json & message) {
    const auto & role = message.at("role");
    const auto & origin = message.at("origin");
    const auto & created = message.at("created_ms");
    if ((role != "user" && role != "assistant") ||
        (origin != "synthetic" && origin != "replacement" &&
         !(origin == "user" && role == "user") &&
         !((origin == "model" || origin == "fixed") && role == "assistant")) ||
        !message.at("author").is_string() || message.at("author") == "" ||
        !message.at("text").is_string() || !created.is_number_integer() ||
        (created.is_number_unsigned() ? created != 0u : created > 0) ||
        message.size() != (origin == "replacement" ? 7u : 6u)) {
        throw std::invalid_argument("invalid imported message");
    }
    if (origin == "replacement") {
        auto it = std::find_if(messages.begin(), messages.end(), [&](const json & old) {
            return old.at("id") == message.at("replaces");
        });
        if (it == messages.end() || it->at("role") != role || it->at("created_ms") > created) {
            throw std::invalid_argument("invalid replacement reference");
        }
        *it = message;
    } else {
        messages.push_back(message);
    }
}

void run_session(const json & history, const std::vector<turn> & turns, int64_t until_ms,
                 const backend & generate, const event_sink & record) {
    int64_t now = 0;
    auto advance_to = [&](int64_t at_ms) {
        if (at_ms < now || at_ms > until_ms) {
            throw std::invalid_argument("time outside the observation interval or out of order");
        }
        now = at_ms;
    };

    size_t seq = 0;
    std::string request_id;
    std::string activation_id;
    auto emit = [&](const char * type, const std::string & source, json data = json::object()) {
        const std::string id = "e" + std::to_string(++seq);
        data.update({{"type", type}, {"source", source}, {"seq", seq}, {"event_id", id}, {"at_ms", now}});
        if (!activation_id.empty()) {
            data["request_id"] = request_id;
            data["activation_id"] = activation_id;
        }
        record(data);
        return id;
    };

    std::vector<json> messages;
    std::set<std::string> ids;
    std::map<std::string, size_t> imported = {
        {"user", 0}, {"fixed", 0}, {"model", 0}, {"synthetic", 0}, {"replacement", 0},
    };
    emit("session_started", "host");
    for (const auto & message : history) {
        const auto id = message.at("id").get<std::string>();
        if (id.empty() || !ids.insert(id).second) {
            throw std::invalid_argument("empty or duplicate message ID");
        }
        import_message(messages, message);
        ++imported.at(message.at("origin").get<std::string>());
        emit("history_imported", "history", {{"message", message}});
    }

    size_t pair_id = 0;
    size_t activations = 0;
    size_t calls = 0;
    size_t answered = 0;
    size_t fixed_outputs = 0;
    size_t model_generations = 0;
    for (const auto & input : turns) {
        advance_to(input.at_ms);
        // An earlier session can have used these IDs, even for replaced messages.
        std::string index;
        do {
            index = std::to_string(++pair_id);
        } while (ids.count("u" + index) || ids.count("o" + index));
        const std::string user_id = "u" + index;
        const json user = {
            {"id", user_id}, {"role", "user"}, {"author", "user"}, {"created_ms", now},
            {"origin", "user"}, {"text", input.text},
        };
        request_id = emit("input_received", "user", {{"message", user}});
        ++activations;
        activation_id = "a" + std::to_string(activations);
        emit("activation_started", "host", {
            {"parent_activation_id", nullptr}, {"timing_source", request_id},
            {"topic_source", user_id}, {"state_source", "session_history"},
        });

        if (input.fail_assembly) {
            emit("input_assembly_failed", "host", {{"cause", "injected"}});
            emit("activation_ended", "host", {
                {"reason", "assembly_error"}, {"backend_called", false}, {"presented", false}, {"answered", false},
            });
            activation_id.clear();
            continue;
        }

        const std::string output_id = "o" + index;
        messages.push_back(user);
        json positions = json::array();
        for (size_t i = 0; i < messages.size(); ++i) {
            positions.push_back({{"position", i}, {"message_id", messages[i].at("id")}});
        }
        emit("input_assembled", "host", {{"message_count", messages.size()}});
        emit("input_submitted", "host", {{"messages", positions}, {"tools", json::array()}});
        ++calls;
        const response output = generate(messages);
        emit("input_evaluated", output.origin, output.evaluation);
        const json assistant = {
            {"id", output_id}, {"role", "assistant"}, {"author", output.author}, {"created_ms", now},
            {"origin", output.origin}, {"text", output.text},
        };
        fixed_outputs += output.origin == "fixed";
        model_generations += output.origin == "model";
        const bool is_answer = output.end == "normal" && !output.operation;
        emit("output_generated", output.origin, {
            {"message", assistant}, {"retained", is_answer},
            {"raw_operation", output.operation ? json(*output.operation) : json(nullptr)},
        });
        emit("generation_ended", output.origin, {{"reason", output.end}, {"evidence", output.evidence}});
        emit("operation_result", "host", inspect_operation(output));
        if (is_answer) {
            messages.push_back(assistant);
            ++answered;
        } else {
            messages.pop_back(); // Only complete answer pairs enter the next input.
        }
        emit("activation_ended", "host", {
            {"reason", output.end}, {"backend_called", true}, {"presented", true}, {"answered", is_answer},
        });
        activation_id.clear();
    }
    advance_to(until_ms);
    emit("session_ended", "host", {
        {"performance_ms", "unknown"},
        {"counts", {
            {"received", turns.size()}, {"activations", activations}, {"backend_calls", calls},
            {"answered", answered}, {"fixed_outputs", fixed_outputs}, {"model_generations", model_generations},
            {"operations_executed", 0}, {"imported_by_origin", imported},
        }},
    });
}

} // namespace mfos
