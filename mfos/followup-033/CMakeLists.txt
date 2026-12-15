cmake_minimum_required(VERSION 3.14...3.28)
project(mfos_followup LANGUAGES C CXX)

set(CMAKE_RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin")
set(LLAMA_BUILD_COMMON ON CACHE BOOL "Build llama-common for template rendering")
add_subdirectory(../.. llama EXCLUDE_FROM_ALL)

add_executable(mfos-render probe.cpp ../prompt.cpp)
target_compile_features(mfos-render PRIVATE cxx_std_17)
target_include_directories(mfos-render PRIVATE ..)
target_link_libraries(mfos-render PRIVATE llama-common vendor::nlohmann)
if (MSVC)
    target_compile_options(mfos-render PRIVATE /utf-8)
endif()
