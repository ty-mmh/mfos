#include "record.h"

#include <stdexcept>

namespace mfos {

lookup_probe read_lookup(const json & spec) {
    if (!spec.is_object() || spec.size() != 2 + spec.count("valid_at_ms") + spec.count("show_result") ||
        !spec.at("allow").is_boolean() || (spec.at("location") != "北棟" && spec.at("location") != "南棟")) {
        throw std::invalid_argument("invalid lookup fixture");
    }
    json valid = "unknown";
    if (spec.contains("valid_at_ms")) {
        valid = timestamp(spec.at("valid_at_ms"));
    }
    return {spec.at("allow").get<bool>(), spec.value("show_result", true), spec.at("location").get<std::string>(), valid};
}

json lookup_tools() {
    const json parameters = {
        {"type", "object"}, {"properties", {{"id", {{"type", "string"}}}}}, {"required", {"id"}},
    };
    return json::array({{
        {"name", "lookup_observation"}, {"description", "観測IDを指定して今回の観測場所を調べる。"},
        {"parameters", parameters},
    }});
}

void configure_lookup(json & settings) {
    settings.erase("calls_per_request");
    settings.update({
        {"operations_enabled", true}, {"tools", lookup_tools()}, {"max_calls_per_request", 2},
        {"max_tool_executions", 1}, {"tool_source", "local_fixed_table"}, {"network", false},
        {"history", "retain_user_and_structured_call_until_final"}, {"tag_policy", "literal_no_authority"},
    });
}

} // namespace mfos
