#pragma once

#include "prompt.h"
#include <csignal>

namespace mfos {

json device_memory(ggml_backend_dev_t device);

struct experiment {
    llama_model * model;
    ggml_backend_dev_t device;
    const prompt_template & tpl;
    llama_context_params params;
    size_t limit;
    std::vector<std::string> stops;
    const volatile std::sig_atomic_t & interrupted;

    // Only the token IDs cross activations, for comparison. No context or sampler survives.
    std::vector<llama_token> previous;
    json tools = nullptr;
    response generate(const std::vector<json> & messages, const observer & observe);
};

} // namespace mfos
