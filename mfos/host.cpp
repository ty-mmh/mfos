#include "host.h"

#include <algorithm>
#include <chrono>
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

static json parse_operation(const std::string & raw) {
    try {
        const auto op = parse_json(raw);
        if (op.is_object() && op.size() == 2 &&
            op.contains("name") && op.at("name").is_string() && op.at("name") != "" &&
            op.contains("arguments") && op.at("arguments").is_object()) {
            return op;
        }
    } catch (const std::invalid_argument &) {
        // A malformed request is an observation, not a failed session.
    }
    return nullptr;
}

struct reservation_ledger {
    std::string created_by;
    std::string creator_activation;
    std::string cancelled_by;
    std::string fired_activation;
    std::string topic;
    int64_t due_ms = 0;

    bool active() const {
        return !created_by.empty() && cancelled_by.empty() && fired_activation.empty();
    }

    json snapshot() const {
        json value = {{"id", "R"}, {"state", "absent"}};
        if (!created_by.empty()) {
            value.update({{"state", "active"}, {"created_by", created_by}, {"due_ms", due_ms}, {"topic", topic}});
            if (!cancelled_by.empty()) {
                value.update({{"state", "cancelled"}, {"cancelled_by", cancelled_by}});
            } else if (!fired_activation.empty()) {
                value.update({{"state", "fired"}, {"fired_activation_id", fired_activation}});
            }
        }
        return value;
    }

    bool allows(const json & op, int64_t now, int64_t check_ms) const {
        const auto & args = op.at("arguments");
        if (now >= check_ms || !args.contains("id") || args.at("id") != "R") {
            return false;
        }
        if (op.at("name") == "cancel") {
            return active() && args.size() == 1;
        }
        return op.at("name") == "reserve" && created_by.empty() && args.size() == 3 &&
               args.contains("due_ms") && args.at("due_ms").is_number_integer() && args.at("due_ms") == check_ms &&
               args.contains("topic") && args.at("topic").is_string() &&
               args.at("topic").get_ref<const std::string &>().find_first_not_of(" \t\r\n") != std::string::npos;
    }

    std::string apply(const json & op, const std::string & event_id, const std::string & activation_id) {
        if (op.at("name") == "cancel") {
            cancelled_by = event_id;
            return "cancelled";
        }
        created_by = event_id;
        creator_activation = activation_id;
        due_ms = op.at("arguments").at("due_ms").get<int64_t>();
        topic = op.at("arguments").at("topic").get<std::string>();
        return "created";
    }
};

static json inspect_operation(const response & output, const reservation_probe * probe,
                              const reservation_ledger & ledger, int64_t now) {
    std::string parse = "absent";
    json op;
    if (output.operation) {
        parse = "skipped";
        if (output.end == "normal") {
            op = parse_operation(*output.operation);
            parse = op.is_null() ? "invalid" : "valid";
        }
    }
    json result = {
        {"requested", output.operation.has_value()}, {"parse", parse},
        {"decision", output.operation ? "denied" : "none"}, {"executed", false},
    };
    if (probe && output.origin == "fixed" && output.generated && !op.is_null() && ledger.allows(op, now, probe->check_ms)) {
        result.update({{"decision", "allowed"}, {"executed", true}, {"operation", op}});
    }
    return result;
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
                 const backend & generate, const event_sink & record, const json & model_load,
                 const reservation_probe * probe) {
    if (probe && (!model_load.is_null() || probe->check_ms < 0 || probe->check_ms > until_ms ||
                  probe->history_phrase.empty())) {
        throw std::invalid_argument("invalid fixed reservation probe");
    }
    reservation_ledger ledger;
    const auto started = std::chrono::steady_clock::now();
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
    if (!model_load.is_null()) {
        emit("model_loaded", "model", model_load);
    }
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
    size_t received = 0;
    bool interrupted = false;
    size_t activations = 0;
    size_t calls = 0;
    size_t answered = 0;
    size_t fixed_outputs = 0;
    size_t model_generations = 0;
    size_t operations = 0;
    bool check_pending = probe != nullptr;
    size_t next = 0;
    while (next < turns.size() || check_pending) {
        if (probe && next < turns.size() && turns[next].at_ms == probe->check_ms) {
            throw std::invalid_argument("user turn at reservation checkpoint is unsupported");
        }
        // Merge one independent clock observation with the user turns, including after the last turn.
        const bool resume = check_pending && (next == turns.size() || probe->check_ms < turns[next].at_ms);
        const turn * input = resume ? nullptr : &turns[next++];
        advance_to(resume ? probe->check_ms : input->at_ms);
        const std::string next_id = "a" + std::to_string(activations + 1);
        if (resume) {
            check_pending = false;
            const bool fire = ledger.active() && ledger.due_ms == now;
            request_id = emit("reservation_checked", "host", {
                {"reservation", ledger.snapshot()}, {"decision", fire ? "fired" : "not_fired"},
                {"reason", fire ? "due" : ledger.created_by.empty() ? "never_created" : "cancelled"},
                {"fired_activation_id", fire ? json(next_id) : json(nullptr)},
            });
            if (!fire) {
                continue;
            }
            ledger.fired_activation = next_id;
        }
        // An earlier session can have used these IDs, even for replaced messages.
        std::string index;
        do {
            index = std::to_string(++pair_id);
        } while (ids.count("u" + index) || ids.count("o" + index));
        json user;
        if (input) {
            user = {
                {"id", "u" + index}, {"role", "user"}, {"author", "user"}, {"created_ms", now},
                {"origin", "user"}, {"text", input->text},
            };
            request_id = emit("input_received", "user", {{"message", user}});
            ++received;
        }
        ++activations;
        activation_id = next_id;
        json start = {
            {"parent_activation_id", resume ? json(ledger.creator_activation) : json(nullptr)},
            {"timing_source", resume ? "R" : request_id}, {"topic_source", resume ? json("R") : user.at("id")},
            {"state_source", "session_history"},
        };
        if (probe) {
            start.update({{"trigger", resume ? "reservation" : "user"}, {"reservation", ledger.snapshot()},
                          {"can_cancel", ledger.active() && now < probe->check_ms}});
        }
        emit("activation_started", "host", start);

        auto finish = [&](json end, const std::string & action) {
            if (probe) {
                end.update({{"reservation", ledger.snapshot()}, {"reservation_action", action},
                            {"user_retained", resume ? json(nullptr) : end.at("answered")},
                            {"achievement", "not_evaluated"}});
            }
            emit("activation_ended", "host", end);
            activation_id.clear();
        };
        if (resume ? !probe->resume : input->fail_assembly) {
            emit("input_assembly_failed", "host", {{"cause", "injected"}});
            finish({
                {"reason", "assembly_error"}, {"backend_called", false}, {"presented", false}, {"answered", false},
            }, "unchanged");
            continue;
        }

        const std::string output_id = "o" + index;
        const size_t history_size = messages.size();
        if (input) {
            messages.push_back(user);
        }
        json positions = json::array();
        json matches = json::array();
        for (size_t i = 0; i < messages.size(); ++i) {
            positions.push_back({{"position", i}, {"message_id", messages[i].at("id")}});
            if (probe && i < history_size &&
                messages[i].at("text").get_ref<const std::string &>().find(probe->history_phrase) != std::string::npos) {
                matches.push_back(positions.back());
            }
        }
        emit("input_assembled", "host", {{"message_count", messages.size()}});
        json submitted = {{"messages", positions}, {"tools", json::array()}};
        if (probe) {
            submitted.update({{"reservation_attachment", ledger.created_by.empty() ? "absent" : "not_shown"},
                              {"history_matches", matches}});
        }
        emit("input_submitted", "host", submitted);
        ++calls;
        const backend & call = resume ? probe->resume : generate;
        const response output = call(messages, [&](const char * type, const json & data) {
            emit(type, model_load.is_null() ? "fixed" : "model", data);
        });
        const json assistant = {
            {"id", output_id}, {"role", "assistant"}, {"author", output.author}, {"created_ms", now},
            {"origin", output.origin}, {"text", output.text},
        };
        const bool complete = output.end == "normal" || output.end == "eog" || output.end == "stop_string";
        const bool has_body = output.text.find_first_not_of(" \t\r\n") != std::string::npos;
        json result = inspect_operation(output, probe, ledger, now);
        const bool executed = result.at("executed").get<bool>();
        const bool is_answer = output.generated && complete && (!output.operation || executed) &&
                               (has_body || (!probe && output.origin == "fixed"));
        if (output.generated) {
            fixed_outputs += output.origin == "fixed";
            model_generations += output.origin == "model";
            emit("output_generated", output.origin, {
                {"message", assistant}, {"retained", is_answer},
                {"raw_operation", output.operation ? json(*output.operation) : json(nullptr)},
            });
        }
        emit("generation_ended", output.origin, {{"reason", output.end}, {"evidence", output.evidence}});
        if (probe && output.generated) {
            result["output_id"] = output_id;
        }
        const std::string operation_id = emit("operation_result", "host", result);
        std::string action = "unchanged";
        if (executed) {
            action = ledger.apply(result.at("operation"), operation_id, activation_id);
            ++operations;
        } else if (ledger.active() && output.generated && output.end == "normal" && !output.operation) {
            action = "kept";
        }
        if (is_answer) {
            messages.push_back(assistant);
            ++answered;
        } else if (input) {
            messages.pop_back();
        }
        finish({
            {"reason", output.end}, {"backend_called", true}, {"presented", output.presented}, {"answered", is_answer},
        }, action);
        if (output.origin == "model" && output.end == "host_stop") {
            interrupted = true;
            emit("session_interrupted", "host");
            break;
        }
    }
    if (!interrupted) {
        advance_to(until_ms);
    }
    const auto elapsed = std::chrono::steady_clock::now() - started;
    json summary = {
        {"performance_ms", model_load.is_null() ? json("unknown") : json(std::chrono::duration<double, std::milli>(elapsed).count())},
        {"counts", {
            {"received", received}, {"activations", activations}, {"backend_calls", calls},
            {"answered", answered}, {"fixed_outputs", fixed_outputs}, {"model_generations", model_generations},
            {"operations_executed", operations}, {"imported_by_origin", imported},
        }},
    };
    if (probe) {
        summary["reservation"] = ledger.snapshot();
        summary["counts"]["reservation_fires"] = ledger.fired_activation.empty() ? 0 : 1;
    }
    emit("session_ended", "host", summary);
}

} // namespace mfos
