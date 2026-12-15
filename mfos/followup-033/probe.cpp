#include "prompt.h"
#include "llama-cpp.h"

#include <iostream>
#include <stdexcept>

using mfos::json;
using mfos::prompt_template;
using mfos::rendered_prompt;

// Independent reference path. Empty definitions and role combinations may bypass the host.
static rendered_prompt direct(const prompt_template & tpl, const json & row) {
    common_chat_templates_inputs inputs;
    inputs.use_jinja = true;
    inputs.add_generation_prompt = true;
    inputs.enable_thinking = false;
    inputs.reasoning_format = COMMON_REASONING_FORMAT_DEEPSEEK;
    for (const auto & message : row.at("messages")) {
        auto & msg = inputs.messages.emplace_back();
        msg.role = message.at("role").get<std::string>();
        msg.content = message.at("text").get<std::string>();
        msg.tool_name = message.value("name", "");
        msg.tool_call_id = message.value("tool_call_id", "");
        if (message.contains("tool_calls")) {
            for (const auto & call : message.at("tool_calls")) {
                const auto & f = call.at("function");
                msg.tool_calls.push_back({f.at("name").get<std::string>(), f.at("arguments").dump(), call.at("id").get<std::string>()});
            }
        }
    }
    if (row.contains("tool")) {
        const auto & t = row.at("tool");
        inputs.tools.push_back({t.at("name").get<std::string>(), t.at("description").get<std::string>(), t.at("parameters").dump()});
    }
    if (row.value("explicit_empty", false)) {
        inputs.chat_template_kwargs["tools"] = "[]";
    }

    rendered_prompt result;
    result.session = common_chat_session(tpl.templates.get(), tpl.vocab, inputs);
    auto append = [&](const char * source, const std::string & text, const std::vector<llama_token> & tokens) {
        const auto begin = result.tokens.size();
        result.tokens.insert(result.tokens.end(), tokens.begin(), tokens.end());
        result.parts.push_back({{"source", source}, {"text", text}, {"begin", begin}, {"end", result.tokens.size()}});
    };
    if (llama_vocab_get_add_bos(tpl.vocab)) {
        const auto bos = llama_vocab_bos(tpl.vocab);
        append("bos", common_token_to_piece(tpl.vocab, bos, true), {bos});
    }
    for (const auto & part : result.session.prompt().parts) {
        append(part.is_input() ? "input" : "template", part.text, common_tokenize(tpl.vocab, part.text, false, !part.is_input()));
    }
    if (llama_vocab_get_add_eos(tpl.vocab)) {
        const auto eos = llama_vocab_eos(tpl.vocab);
        append("eos", common_token_to_piece(tpl.vocab, eos, true), {eos});
    }
    return result;
}

static json record(const rendered_prompt & prompt) {
    return {
        {"text", prompt.session.prompt().str()}, {"suffix", prompt.session.generation_prompt()},
        {"parts", prompt.parts}, {"ids", prompt.tokens}, {"template_stops", prompt.session.additional_stops()},
    };
}

static json run(const char * path, const json & suite) {
    auto params = llama_model_default_params();
    params.n_gpu_layers = 0;
    params.vocab_only = true;
    llama_model_ptr model(llama_model_load_from_file(path, params));
    if (!model) {
        throw std::runtime_error("failed to load vocabulary");
    }
    prompt_template tpl(model.get());
    json report = {
        {"embedded", tpl.embedded}, {"applied", tpl.source},
        {"variant", common_chat_templates_source(tpl.templates.get(), "tool_use")},
    };
    for (const auto & row : suite.at("cases")) {
        const auto key = row.at("key").get<std::string>();
        auto & out = report["cases"][key];
        try {
            if (row.at("path") == "mfos") {
                const auto messages = row.at("messages").get<std::vector<json>>();
                const json tools = row.contains("tool") ? json::array({row.at("tool")}) : json(nullptr);
                const auto rendered = mfos::render_prompt(tpl, messages, tools);
                out = record(rendered);
                const bool same = out == record(direct(tpl, row));
                out["matches_direct"] = same;
                if (!tools.empty() && !messages.empty() && messages.back().at("role") == "tool") {
                    out["result_trace"] = mfos::trace_result(tpl, messages, tools, rendered);
                }
            } else if (row.at("path") == "direct") {
                out = record(direct(tpl, row));
            } else {
                throw std::invalid_argument("unknown render path");
            }
        } catch (const std::exception & e) {
            if (key != "tail_system") {
                throw;
            }
            out = {{"error", e.what()}};
        }
    }
    for (const auto & item : suite.at("pieces")) {
        const auto s = item.get<std::string>();
        const auto body = common_tokenize(tpl.vocab, s, false, false);
        const auto markup = common_tokenize(tpl.vocab, s, false, true);
        report["pieces"][s] = {
            {"input", body},
            {"template", markup},
        };
        if (suite.value("token_attributes", false)) {
            for (const auto * ids : {&body, &markup}) {
                for (const auto id : *ids) {
                    report["tokens"][std::to_string(id)] = {
                        {"attr", llama_vocab_get_attr(tpl.vocab, id)},
                        {"eog", llama_vocab_is_eog(tpl.vocab, id)},
                    };
                }
            }
        }
    }
    return report;
}

int main(int argc, char ** argv) {
    if (argc != 2) {
        std::cerr << "usage: mfos-render MODEL.gguf < cases.json > report.json\n";
        return 2;
    }
    llama_backend_init();
    int status = 0;
    try {
        json suite;
        std::cin >> suite;
        std::cout << run(argv[1], suite).dump() << '\n';
        if (!std::cout) {
            throw std::runtime_error("failed to write report");
        }
    } catch (const std::exception & e) {
        std::cerr << e.what() << '\n';
        status = 1;
    }
    llama_backend_free();
    return status;
}
