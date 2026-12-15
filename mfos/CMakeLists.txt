cmake_minimum_required(VERSION 3.14...3.28)

if (CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
    project(mfos LANGUAGES CXX)
    include(CTest)
    add_subdirectory(../vendor/nlohmann nlohmann)
    include(../cmake/build-info.cmake)
    set(MFOS_BUILD_A1 ON)
endif()

function(mfos_experiment target)
    set(sources ${ARGN} host.cpp host.h lookup.cpp record.cpp record.h CMakeLists.txt)
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS ${sources})
    foreach (file IN LISTS sources)
        file(SHA256 "${CMAKE_CURRENT_SOURCE_DIR}/${file}" digest)
        string(APPEND digests "${digest}")
    endforeach()
    string(SHA256 source_digest "${digests}")
    add_executable(${target} ${sources})
    target_compile_features(${target} PRIVATE cxx_std_17)
    if (MSVC)
        target_compile_options(${target} PRIVATE /utf-8)
    endif()
    target_link_libraries(${target} PRIVATE vendor::nlohmann)
    target_compile_definitions(${target} PRIVATE
        MFOS_REVISION="${BUILD_COMMIT}"
        MFOS_SOURCES="${source_digest}"
        MFOS_COMPILER="${CMAKE_CXX_COMPILER_ID} ${CMAKE_CXX_COMPILER_VERSION}"
        MFOS_PLATFORM="${CMAKE_SYSTEM_NAME} ${CMAKE_SYSTEM_PROCESSOR}")
endfunction()

if (MFOS_BUILD_A1)
    mfos_experiment(mfos-a1 a1.cpp)
endif()

if (MFOS_BUILD_A2)
    if (NOT TARGET llama-common)
        message(FATAL_ERROR "Configure A2 from the repository root with LLAMA_BUILD_COMMON=ON")
    endif()
    mfos_experiment(mfos-a2 a2.cpp inference.cpp inference.h prompt.cpp prompt.h)
    target_link_libraries(mfos-a2 PRIVATE llama-common vendor::hash)
endif()

if (BUILD_TESTING)
    find_package(Python3 3.8 REQUIRED COMPONENTS Interpreter)
endif()

if (BUILD_TESTING AND MFOS_BUILD_A2)
    add_test(NAME mfos-a2-ranges
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/check_a2.py" --self-test)
endif()

if (BUILD_TESTING AND MFOS_BUILD_A1)
    foreach (case idle normal assembly malformed stops provenance corruption invalid)
        add_test(NAME mfos-a1-${case}
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/test_a1.py" "$<TARGET_FILE:mfos-a1>" ${case})
    endforeach()
    add_test(NAME mfos-a4-reservation
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/test_a4.py" "$<TARGET_FILE:mfos-a1>")
    add_test(NAME mfos-a4-errors
        COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/test_a4_errors.py" "$<TARGET_FILE:mfos-a1>")
    add_test(NAME mfos-a5-fixed
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/test_a5_fixed.py" "$<TARGET_FILE:mfos-a1>")
endif()
