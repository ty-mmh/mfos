cmake_minimum_required(VERSION 3.14...3.28)

if (CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
    project(mfos LANGUAGES CXX)
    include(CTest)
    add_subdirectory(../vendor/nlohmann nlohmann)
    include(../cmake/build-info.cmake)
endif()

# Identify local changes as well as the base commit.
set(mfos_sources a1.cpp host.cpp host.h CMakeLists.txt)
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS ${mfos_sources})
foreach (file IN LISTS mfos_sources)
    file(SHA256 "${CMAKE_CURRENT_SOURCE_DIR}/${file}" digest)
    string(APPEND mfos_digests "${digest}")
endforeach()
string(SHA256 mfos_digest "${mfos_digests}")

add_executable(mfos-a1 a1.cpp host.cpp)
target_compile_features(mfos-a1 PRIVATE cxx_std_17)
target_link_libraries(mfos-a1 PRIVATE vendor::nlohmann)
target_compile_definitions(mfos-a1 PRIVATE
    MFOS_REVISION="${BUILD_COMMIT}"
    MFOS_SOURCES="${mfos_digest}"
    MFOS_COMPILER="${CMAKE_CXX_COMPILER_ID} ${CMAKE_CXX_COMPILER_VERSION}"
    MFOS_PLATFORM="${CMAKE_SYSTEM_NAME} ${CMAKE_SYSTEM_PROCESSOR}")

if (BUILD_TESTING)
    find_package(Python3 3.8 REQUIRED COMPONENTS Interpreter)
    foreach (case idle normal assembly malformed stops provenance corruption invalid)
        add_test(NAME mfos-a1-${case}
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/test_a1.py" "$<TARGET_FILE:mfos-a1>" ${case})
    endforeach()
endif()
