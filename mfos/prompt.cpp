#include "prompt.h"

#include <stdexcept>

namespace mfos {

prompt_template::prompt_template(const llama_model * model) {
    const char * raw = llama_model_chat_template(model, nullptr);
    if (!raw || !*raw) {
        throw std::invalid_argument("missing embedded chat template");
    }
    embedded = raw;
    vocab = llama_model_get_vocab(model);
    templates = common_chat_templates_init(model, "");
    source = common_chat_templates_source(templates.get());
}

rendered_prompt render_prompt(const prompt_template & tpl, const std::vector<json> & messages, const json & tools) {
    common_chat_templates_inputs inputs;
    inputs.use_jinja = true;
    inputs.add_generation_prompt = true;
    inputs.enable_thinking = false;
    inputs.reasoning_format = COMMON_REASONING_FORMAT_DEEPSEEK;
    for (const auto & tool : tools) {
        inputs.tools.push_back({tool.at("name").get<std::string>(), tool.at("description").get<std::string>(),
                                tool.at("parameters").dump()});
    }
    for (const auto & message : messages) {
        auto & msg = inputs.messages.emplace_back();
        msg.role = message.at("role").get<std::string>();
        msg.content = message.at("text").get<std::string>();
        if (!tools.empty() && message.contains("tool_calls")) {
            for (const auto & call : message.at("tool_calls")) {
                const auto & fn = call.at("function");
                msg.tool_calls.push_back({fn.at("name").get<std::string>(), fn.at("arguments").dump(),
                                          call.at("id").get<std::string>()});
            }
        }
        if (!tools.empty() && msg.role == "tool") {
            msg.tool_name = message.at("author").get<std::string>();
            msg.tool_call_id = message.at("tool_call_id").get<std::string>();
        }
    }

    rendered_prompt result;
    result.session = common_chat_session(tpl.templates.get(), tpl.vocab, inputs);
    auto append = [&](const char * source, const std::string & text, const std::vector<llama_token> & tokens) {
        const auto begin = result.tokens.size();
        result.tokens.insert(result.tokens.end(), tokens.begin(), tokens.end());
        result.parts.push_back({{"source", source}, {"text", text}, {"begin", begin}, {"end", result.tokens.size()}});
    };

    // Match the server's text-only path with chat_input_special disabled.
    if (llama_vocab_get_add_bos(tpl.vocab)) {
        const auto bos = llama_vocab_bos(tpl.vocab);
        append("bos", common_token_to_piece(tpl.vocab, bos, true), {bos});
    }
    for (const auto & part : result.session.prompt().parts) {
        append(part.is_input() ? "input" : "template", part.text,
               common_tokenize(tpl.vocab, part.text, /* add_special */ false, /* parse_special */ !part.is_input()));
    }
    if (llama_vocab_get_add_eos(tpl.vocab)) {
        const auto eos = llama_vocab_eos(tpl.vocab);
        append("eos", common_token_to_piece(tpl.vocab, eos, true), {eos});
    }
    return result;
}

// Change only the result. A matching quote in the user's request must not count as delivery.
json trace_result(const prompt_template & tpl, const std::vector<json> & messages, const json & tools,
                  const rendered_prompt & rendered) {
    const auto & tool = messages.back();
    json proof = {
        {"status", "unconfirmed"}, {"message_id", tool.at("id")}, {"call_id", tool.at("tool_call_id")},
        {"method", "replace_result_only"}, {"range", nullptr},
    };
    auto control = messages;
    const std::string marker = "MFOS_RESULT_CONTROL";
    control.back()["text"] = marker;
    const auto other = render_prompt(tpl, control, tools);
    if (rendered.parts.size() != other.parts.size() || rendered.tokens == other.tokens) {
        return proof;
    }
    for (size_t i = 0; i < rendered.parts.size(); ++i) {
        const auto & a = rendered.parts.at(i);
        const auto & b = other.parts.at(i);
        if (a.at("source") != b.at("source")) {
            return proof;
        }
        if (a.at("text") == b.at("text")) {
            continue;
        }
        if (!proof.at("range").is_null() || a.at("source") != "input" || a.at("text") != tool.at("text") ||
            b.at("text") != marker || a.at("begin") == a.at("end")) {
            proof["range"] = nullptr;
            return proof;
        }
        proof["range"] = json::array({a.at("begin"), a.at("end")});
    }
    if (!proof.at("range").is_null()) {
        proof["status"] = "shown";
    }
    return proof;
}

} // namespace mfos
