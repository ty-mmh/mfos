#include "inference.h"

#include "llama-cpp.h"
#include "unicode.h"

#include <algorithm>
#include <chrono>

namespace mfos {

using clock_type = std::chrono::steady_clock;

json device_memory(ggml_backend_dev_t device) {
    size_t free = 0, total = 0;
    ggml_backend_dev_memory(device, &free, &total);
    if (!total || free > total) {
        return "unknown";
    }
    return {{"total_bytes", total}, {"used_bytes", total - free}};
}

static json positions(llama_context * ctx) {
    const auto mem = llama_get_memory(ctx);
    return {llama_memory_seq_pos_min(mem, 0), llama_memory_seq_pos_max(mem, 0)};
}

// Do not expose a partial UTF-8 character or a possible stop string to the streaming parser.
static size_t safe_end(const std::string & text, const std::vector<std::string> & stops) {
    size_t end = text.size();
    for (const auto & stop : stops) {
        if (stop.empty()) {
            continue;
        }
        for (size_t n = std::min(text.size(), stop.size() - 1); n > 0; --n) {
            if (text.compare(text.size() - n, n, stop, 0, n) == 0) {
                end = std::min(end, text.size() - n);
                break;
            }
        }
    }
    size_t i = 0;
    while (i < end) {
        const auto code = common_parse_utf8_codepoint(text, i);
        if (code.status != utf8_parse_result::SUCCESS) {
            break;
        }
        i += code.bytes_consumed;
    }
    return i;
}

static json compare_input(const std::vector<llama_token> & previous, const rendered_prompt & prompt, const llama_vocab * vocab) {
    const auto & ids = prompt.tokens;
    const auto mismatch = std::mismatch(previous.begin(), previous.end(), ids.begin(), ids.end());
    const size_t prefix = mismatch.first - previous.begin();
    json difference = nullptr;
    json pieces = nullptr;
    if (!previous.empty() && (prefix != previous.size() || prefix != ids.size())) {
        difference = {
            {"position", prefix},
            {"previous_id", prefix == previous.size() ? json(nullptr) : json(previous[prefix])},
            {"current_id", prefix == ids.size() ? json(nullptr) : json(ids[prefix])},
        };
        auto piece = [&](const std::vector<llama_token> & tokens) -> json {
            if (prefix == tokens.size()) {
                return nullptr;
            }
            const auto text = common_token_to_piece(vocab, tokens[prefix], true);
            // A token may end in the middle of a UTF-8 character.
            return safe_end(text, {}) == text.size() ? json(text) : json(std::vector<uint8_t>(text.begin(), text.end()));
        };
        pieces = {{"previous", piece(previous)}, {"current", piece(ids)}};
    }
    return {
        {"text", prompt.session.prompt().str()}, {"suffix", prompt.session.generation_prompt()},
        {"parts", prompt.parts}, {"ids", ids}, {"common_prefix", prefix}, {"first_difference", difference},
        {"difference_pieces", pieces}, {"template_stops", prompt.session.additional_stops()},
    };
}

static void finish_lookup(common_chat_session & session, const llama_vocab * vocab, const common_chat_input & chunk,
                          response & result, const observer & observe) {
    json trace = {{"status", "incomplete"}, {"stop", result.end}, {"calls", json::array()}};
    if (result.end == "eog" || result.end == "stop_string") {
        // Do not reuse a partial streaming parse as authority for execution.
        auto full = chunk;
        full.prepend(common_chat_input_tokenize(vocab, session.generation_prompt()));
        try {
            common_peg_parse_context ctx(full.text, full.tokens, COMMON_PEG_PARSE_FLAG_COMPLETE);
            const auto parsed = session.parser().parse(ctx);
            trace["bytes"] = full.size();
            trace["consumed"] = parsed.end;
            if (!parsed.success() || parsed.end != full.size() || !parsed.invalid_utf8.empty()) {
                throw std::invalid_argument("incomplete parse");
            }
            const auto & message = session.finish(chunk);
            result.text = message.content;
            for (const auto & call : message.tool_calls) {
                trace["calls"].push_back({{"name", call.name}, {"arguments", call.arguments}, {"model_id", call.id}});
            }
            if (!message.tool_calls.empty()) {
                if (message.tool_calls.size() != 1 || result.end != "eog") {
                    throw std::invalid_argument("expected one complete call at EOG");
                }
                const auto & call = message.tool_calls.front();
                const auto args = parse_json(call.arguments);
                result.operation = json{{"name", call.name}, {"arguments", args}}.dump();
            }
            trace["status"] = "complete";
        } catch (const std::exception & e) {
            result.end = "parse_error";
            trace["status"] = "invalid";
            trace["reason"] = e.what();
        }
    }
    observe("tool_parse", trace);
}

response experiment::generate(const std::vector<json> & messages, const observer & observe) {
    const auto start = clock_type::now();
    auto elapsed = [&]() { return std::chrono::duration<double, std::milli>(clock_type::now() - start).count(); };
    if (interrupted) {
        return {"libllama", "model", "", "host_stop", std::nullopt, {{"signal", "SIGINT"}}, false, false};
    }
    auto prompt = render_prompt(tpl, messages, tools);
    observe("input_rendered", compare_input(previous, prompt, tpl.vocab));
    if (!tools.empty() && messages.back().at("role") == "tool") {
        observe("tool_result_rendered", trace_result(tpl, messages, tools, prompt));
    }
    previous.clear();
    const auto & ids = prompt.tokens;
    response result{"libllama", "model", "", "inference_error", std::nullopt, nullptr, false, false};
    if (ids.empty() || ids.size() > params.n_ctx - limit) {
        result.evidence = {{"stage", "input_size"}, {"tokens", ids.size()}};
        return result;
    }
    llama_context_ptr ctx(llama_init_from_model(model, params));
    llama_sampler_ptr sampler(llama_sampler_init_greedy());
    if (!ctx || !sampler) {
        result.evidence = {{"stage", "initialization"}};
        return result;
    }
    llama_batch_ext_ptr batch(llama_batch_ext_init(ctx.get()));
    const auto initial = positions(ctx.get());
    observe("context_created", {
        {"memory", initial}, {"n_ctx", llama_n_ctx(ctx.get())}, {"n_batch", llama_n_batch(ctx.get())},
        {"gpu", device_memory(device)}, {"elapsed_ms", elapsed()},
    });
    if (!batch || initial != json::array({-1, -1})) {
        result.evidence = {{"stage", "initial_memory"}};
        return result;
    }

    auto process = [&](const char * phase, const std::vector<llama_token> & tokens) {
        if (interrupted) {
            result.end = "host_stop";
            result.evidence = {{"stage", phase}, {"signal", "SIGINT"}};
            return false;
        }
        const size_t begin = previous.size();
        llama_batch_ext_clear(batch.get());
        for (size_t i = 0; i < tokens.size(); ++i) {
            const auto index = llama_batch_ext_add_token(batch.get(), 0, tokens[i]);
            const llama_pos pos = static_cast<llama_pos>(begin + i);
            if (index < 0 || !llama_batch_ext_set_pos(batch.get(), index, &pos) ||
                (i + 1 == tokens.size() && !llama_batch_ext_set_output_logits(batch.get(), index, true))) {
                result.evidence = {{"stage", "batch"}, {"position", pos}};
                return false;
            }
        }
        const auto before = positions(ctx.get());
        const int rc = llama_process(ctx.get(), LLAMA_PROCESS_TYPE_DECODE, batch.get());
        llama_synchronize(ctx.get());
        const auto after = positions(ctx.get());
        observe("process", {
            {"phase", phase}, {"begin", begin}, {"end", begin + tokens.size()}, {"ids", tokens},
            {"rc", rc}, {"before", before}, {"after", after},
            {"evaluated", rc == 0 ? "complete" : (rc == 2 || rc < -1 ? "unknown" : "none")},
        });
        if (rc != 0) {
            result.end = rc == 2 ? "host_stop" : "inference_error";
            result.evidence = {{"stage", phase}, {"rc", rc}};
            return false;
        }
        previous.insert(previous.end(), tokens.begin(), tokens.end());
        return true;
    };
    while (previous.size() < ids.size()) {
        const size_t end = std::min(ids.size(), previous.size() + llama_n_batch(ctx.get()));
        if (!process("input", {ids.begin() + previous.size(), ids.begin() + end})) {
            break;
        }
    }
    result.presented = previous.size() == ids.size();
    observe("input_evaluated", {
        {"status", result.presented ? "complete" : "failed"}, {"restored", nullptr},
        {"reused", {0, 0}}, {"fresh", {0, previous.size()}}, {"elapsed_ms", elapsed()},
    });
    if (!result.presented) {
        return result;
    }

    auto stop_strings = prompt.session.additional_stops();
    stop_strings.insert(stop_strings.end(), stops.begin(), stops.end());
    std::vector<llama_token> sampled;
    common_chat_input chunk;
    size_t fed = 0;
    size_t evaluated_bytes = 0;
    size_t stop_offset = std::string::npos;
    double first = 0, last = 0;
    json visible = nullptr;
    for (size_t n = 0; n < limit; ++n) {
        if (interrupted) {
            result.end = "host_stop";
            result.evidence = {{"stage", "sampling"}, {"signal", "SIGINT"}};
            break;
        }
        const llama_token token = llama_sampler_sample(sampler.get(), ctx.get(), -1);
        last = elapsed();
        if (sampled.empty()) {
            first = last;
        }
        sampled.push_back(token);
        const bool eog = llama_vocab_is_eog(tpl.vocab, token);
        const auto piece = common_token_to_piece(tpl.vocab, token, true);
        result.evidence = {{"id", token}, {"is_eog", eog}};
        if (eog) {
            result.end = "eog";
            result.evidence["piece"] = piece;
            break;
        }
        chunk.append(piece, token);
        size_t match = std::string::npos;
        for (const auto & stop : stop_strings) {
            const size_t pos = chunk.text.find(stop);
            if (!stop.empty() && pos < match) {
                match = pos;
                result.evidence["stop_string"] = stop;
            }
        }
        if (match != std::string::npos) {
            result.end = "stop_string";
            result.evidence["byte_offset"] = match;
            stop_offset = match;
            break;
        }
        const size_t end = safe_end(chunk.text, stop_strings);
        if (tools.empty() && visible.is_null() && end > fed) {
            const auto & partial = prompt.session.feed(chunk.substr(fed, end - fed));
            fed = end;
            if (partial.content.find_first_not_of(" \t\r\n") != std::string::npos) {
                visible = elapsed();
            }
        }
        if (n + 1 == limit) {
            result.end = "token_limit";
            break;
        }
        if (!process("generation", {token})) {
            break;
        }
        evaluated_bytes = chunk.size();
    }
    const size_t complete_bytes = safe_end(chunk.text, {});
    const size_t end = std::min(complete_bytes, stop_offset);
    result.generated = !sampled.empty();
    if (tools.empty()) {
        result.text = prompt.session.finish(chunk.substr(fed, end - fed)).content;
    } else {
        if (result.end == "eog" && end != chunk.size()) {
            result.end = "parse_error";
        }
        finish_lookup(prompt.session, tpl.vocab, chunk.substr(0, end), result, observe);
    }
    if (tools.empty() && visible.is_null() && result.text.find_first_not_of(" \t\r\n") != std::string::npos) {
        visible = elapsed();
    }
    observe("generation_trace", {
        {"sampled_ids", sampled}, {"begin", ids.size()}, {"evaluated_end", previous.size()},
        {"evaluated_bytes", evaluated_bytes},
        {"raw_text", chunk.text.substr(0, complete_bytes)}, {"incomplete_bytes", chunk.size() - complete_bytes},
        {"first_visible_ms", visible},
        {"first_sample_ms", sampled.empty() ? json(nullptr) : json(first)},
        {"tokens_per_second", last > first ? json(1000.0 * (sampled.size() - 1) / (last - first)) : json(nullptr)},
        {"elapsed_ms", elapsed()},
    });
    return result;
}

} // namespace mfos
