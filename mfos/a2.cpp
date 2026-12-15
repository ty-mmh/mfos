#include "inference.h"
#include "record.h"

#include "llama-cpp.h"
#include <hash/hash.h>
extern "C" {
#include <hash/sha256/sha256.h>
}

#include <chrono>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <mutex>
#include <sstream>
#include <stdexcept>

namespace {

using mfos::json;
using clock_type = std::chrono::steady_clock;
volatile std::sig_atomic_t interrupted = 0;

std::string file_digest(const char * path) {
    std::ifstream in(path, std::ios::binary);
    std::vector<unsigned char> buffer(1024 * 1024);
    sha256_t state;
    sha256_init(&state);
    while (in) {
        in.read(reinterpret_cast<char *>(buffer.data()), buffer.size());
        sha256_update(&state, buffer.data(), static_cast<size_t>(in.gcount()));
    }
    if (!in.eof() || in.bad()) {
        throw std::runtime_error("could not read GGUF");
    }
    unsigned char digest[SHA256_DIGEST_SIZE];
    sha256_final(&state, digest);
    std::ostringstream hex;
    for (unsigned char byte : digest) {
        hex << std::hex << std::setw(2) << std::setfill('0') << int(byte);
    }
    return hex.str();
}

struct diagnostics {
    std::mutex mutex;
    std::vector<std::string> warnings;
    std::vector<std::string> allocation;

    static void log(ggml_log_level level, const char * text, void * data) {
        auto & self = *static_cast<diagnostics *>(data);
        std::lock_guard<std::mutex> guard(self.mutex);
        const std::string line(text);
        if (level == GGML_LOG_LEVEL_WARN || level == GGML_LOG_LEVEL_ERROR) {
            self.warnings.push_back(line);
            std::cerr << line;
        } else if (line.find("offloaded ") != std::string::npos || line.find("buffer size") != std::string::npos ||
                   line.find("KV cache, size =") != std::string::npos || line.find("llama_kv_cache: size =") != std::string::npos ||
                   line.find("llama_memory_recurrent: size =") != std::string::npos) {
            self.allocation.push_back(line);
        }
    }

    json take() {
        std::lock_guard<std::mutex> guard(mutex);
        json value = {{"warnings", warnings}, {"allocation", allocation}};
        warnings.clear();
        allocation.clear();
        return value;
    }
};

void run(const char * path, const char * input, const char * dir, diagnostics & log) {
    if (std::filesystem::exists(dir)) {
        throw std::invalid_argument("output directory already exists");
    }
    const auto scenario = mfos::read_json(input);
    const auto limit = mfos::timestamp(scenario.at("max_tokens"));
    const auto until = mfos::timestamp(scenario.at("until_ms"));
    const auto stops = scenario.at("stop_strings").get<std::vector<std::string>>();
    const bool swa_full = scenario.value("swa_full", false);
    if (scenario.size() != 5 + scenario.count("swa_full") + scenario.count("lookup") ||
        !scenario.at("history").is_array() || !scenario.at("turns").is_array() ||
        limit < 1 || limit > 160 || scenario.at("turns").empty()) {
        throw std::invalid_argument("invalid scenario or generation budget");
    }
    std::optional<mfos::lookup_probe> lookup;
    if (scenario.contains("lookup")) {
        if (scenario.at("turns").size() != 1 || !scenario.at("history").empty() || !stops.empty()) {
            throw std::invalid_argument("lookup expects a single user turn, no history or custom stops");
        }
        lookup = mfos::read_lookup(scenario.at("lookup"));
    }
    for (const auto & stop : stops) {
        if (stop.empty()) {
            throw std::invalid_argument("empty stop string");
        }
    }
    std::vector<mfos::turn> turns;
    for (const auto & item : scenario.at("turns")) {
        const auto at = mfos::timestamp(item.at("at_ms"));
        if (item.size() != 2 || at > until || (!turns.empty() && at < turns.back().at_ms)) {
            throw std::invalid_argument("invalid user turn");
        }
        turns.push_back({at, item.at("text").get<std::string>(), false});
    }

    auto device = ggml_backend_dev_by_name("CUDA0");
    if (!device) {
        throw std::runtime_error("A2 requires CUDA0");
    }
    const auto model_digest = file_digest(path);
    ggml_backend_dev_t devices[] = {device, nullptr};
    auto mp = llama_model_default_params();
    mp.devices = devices;
    mp.n_gpu_layers = -1;
    const auto before = mfos::device_memory(device);
    const auto start = clock_type::now();
    llama_model_ptr model(llama_model_load_from_file(path, mp));
    if (!model) {
        throw std::runtime_error("failed to load model");
    }
    const auto load_ms = std::chrono::duration<double, std::milli>(clock_type::now() - start).count();
    char architecture[64] = {}, file_type[32] = {};
    llama_model_meta_val_str(model.get(), "general.architecture", architecture, sizeof(architecture));
    llama_model_meta_val_str(model.get(), "general.file_type", file_type, sizeof(file_type));
    const std::string arch(architecture);
    if ((arch != "qwen35" && arch != "gemma4") || std::string(file_type) != std::to_string(LLAMA_FTYPE_MOSTLY_Q4_K_M)) {
        throw std::invalid_argument("expected Qwen3.5 or Gemma 4 in Q4_K_M");
    }
    const mfos::prompt_template tpl(model.get());
    const json load = {
        {"load_ms", load_ms}, {"gpu_before", before}, {"gpu_after", mfos::device_memory(device)},
        {"diagnostics", log.take()}, {"warmup", false},
    };
    std::vector<llama_token> eog;
    for (llama_token id = 0; id < llama_vocab_n_tokens(tpl.vocab); ++id) {
        if (llama_vocab_is_eog(tpl.vocab, id)) {
            eog.push_back(id);
        }
    }
    auto cp = llama_context_default_params();
    cp.n_ctx = 8192;
    cp.n_seq_max = 1;
    cp.swa_full = swa_full;
    cp.n_threads = cp.n_threads_batch = 8;
    cp.flash_attn_type = LLAMA_FLASH_ATTN_TYPE_ENABLED;
    json settings = {
        {"backend", "libllama"}, {"clock", "virtual_ms"}, {"performance_clock", "steady_clock"},
        {"device", ggml_backend_dev_description(device)}, {"gpu_layers_requested", "all"},
        {"architecture", arch}, {"quantization", "Q4_K_M"}, {"model_sha256", model_digest},
        {"model_file", std::filesystem::path(path).filename().string()},
        {"embedded_template_sha256", hash_sha256_hex(tpl.embedded.data(), tpl.embedded.size())},
        {"template_sha256", hash_sha256_hex(tpl.source.data(), tpl.source.size())},
        {"template", "default"}, {"jinja", true}, {"enable_thinking", false}, {"chat_input_special", false},
        {"cache_prompt", false}, {"context", "new_per_activation"}, {"sampler", "new_greedy_per_activation"},
        {"seed", 42}, {"uses_randomness", false}, {"temperature", 0}, {"max_tokens", limit},
        {"n_ctx", cp.n_ctx}, {"n_seq_max", cp.n_seq_max}, {"threads", cp.n_threads}, {"flash_attention", true},
        {"swa_full", cp.swa_full}, {"n_ubatch", cp.n_ubatch}, {"n_batch", cp.n_batch},
        {"eog_ids", eog}, {"calls_per_request", 1}, {"operations_enabled", false},
    };
    mfos::experiment engine{model.get(), device, tpl, cp, static_cast<size_t>(limit), stops, interrupted, {}};
    if (lookup) {
        mfos::configure_lookup(settings);
        engine.tools = settings.at("tools");
    }
    bool failed = false;
    auto generate = [&](const std::vector<json> & messages, const mfos::observer & observe) {
        auto result = engine.generate(messages, observe);
        if (lookup && interrupted && result.end != "host_stop") {
            result.end = "host_stop";
            result.evidence = {{"stage", "before_dispatch"}, {"signal", "SIGINT"}};
        }
        result.evidence["diagnostics"] = log.take();
        failed |= result.end == "inference_error" || result.end == "host_stop";
        return result;
    };
    const auto counts = mfos::capture(dir, lookup ? 5 : 2, settings, scenario, [&](const mfos::event_sink & sink) {
        mfos::run_session(scenario.at("history"), turns, until, generate, sink, load, nullptr, lookup ? &*lookup : nullptr);
    });
    if (failed) {
        throw std::runtime_error("inference interrupted or failed, see events.jsonl");
    }
    std::cout << "recorded " << dir << " " << counts.dump() << '\n';
}

} // namespace

int main(int argc, char ** argv) {
    if (argc != 4) {
        std::cerr << "usage: mfos-a2 MODEL.gguf SCENARIO.json NEW_DIR\n";
        return 2;
    }
    diagnostics log;
    llama_log_set(diagnostics::log, &log);
    llama_backend_init();
    std::signal(SIGINT, [](int) { interrupted = 1; });
    int rc = 0;
    try {
        run(argv[1], argv[2], argv[3], log);
    } catch (const std::exception & e) {
        std::cerr << "mfos-a2: " << e.what() << '\n';
        rc = 1;
    }
    llama_backend_free();
    llama_log_set(nullptr, nullptr);
    return rc;
}
