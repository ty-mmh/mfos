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

rendered_prompt render_prompt(const prompt_template & tpl, const std::vector<json> & messages) {
    common_chat_templates_inputs inputs;
    inputs.use_jinja = true;
    inputs.add_generation_prompt = true;
    inputs.enable_thinking = false;
    inputs.reasoning_format = COMMON_REASONING_FORMAT_DEEPSEEK;
    for (const auto & message : messages) {
        auto & msg = inputs.messages.emplace_back();
        msg.role = message.at("role").get<std::string>();
        msg.content = message.at("text").get<std::string>();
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

} // namespace mfos
