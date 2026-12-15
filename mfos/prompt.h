#pragma once

#include "host.h"
#include "chat.h"

namespace mfos {

struct prompt_template {
    explicit prompt_template(const llama_model * model);

    const llama_vocab * vocab;
    common_chat_templates_ptr templates;
    std::string embedded;
    std::string source;
};

struct rendered_prompt {
    common_chat_session session;
    std::vector<llama_token> tokens;
    json parts = json::array();
};

rendered_prompt render_prompt(const prompt_template & tpl, const std::vector<json> & messages, const json & tools = nullptr);
json trace_result(const prompt_template & tpl, const std::vector<json> & messages, const json & tools,
                  const rendered_prompt & rendered);

} // namespace mfos
