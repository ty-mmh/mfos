#pragma once

#include "host.h"

#include <filesystem>

namespace mfos {

json read_json(const std::filesystem::path & path);
int64_t timestamp(const json & value);

json capture(const std::filesystem::path & dir, int version, const json & settings, const json & scenario,
             const std::function<void(const event_sink &)> & run_session);

} // namespace mfos
