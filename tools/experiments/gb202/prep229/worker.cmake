# SPDX-License-Identifier: MIT
# Isolated allocation-free resume_signal candidate beside the original target.
set(PREP229_ADAPTER "${CMAKE_SOURCE_DIR}/native/pearl/pearl_input.cpp")
file(READ "${PREP229_ADAPTER}" PREP229_SOURCE)
set(PREP229_OLD [=[    std::vector<std::uint64_t> dirty;
    dirty.reserve(static_cast<std::size_t>(request.attempt_index - cache.attempt) *
                  (fullk::inner / digest_chunk));
    cache.state = SignalState::invalid;
    for (std::uint32_t index = cache.attempt + 1; index <= request.attempt_index; ++index) {
        mutate_cached_row(cache, request, index);
        mark_changed_row(dirty, cache.changed_row);
    }
    digest_signal(cache, job_key, dirty.data(), dirty.size(), false, control);]=])
set(PREP229_NEW [=[    std::array<std::uint64_t, max_attempts * (fullk::inner / digest_chunk)> dirty;
    std::size_t dirty_count = 0;
    cache.state = SignalState::invalid;
    for (std::uint32_t index = cache.attempt + 1; index <= request.attempt_index; ++index) {
        mutate_cached_row(cache, request, index);
        const auto base = static_cast<std::uint64_t>(cache.changed_row) *
                          static_cast<std::uint64_t>(fullk::inner);
        for (std::uint64_t offset = 0; offset < static_cast<std::uint64_t>(fullk::inner);
             offset += digest_chunk) {
            dirty[dirty_count++] = base + offset;
        }
    }
    digest_signal(cache, job_key, dirty.data(), dirty_count, false, control);]=])
string(REPLACE "${PREP229_OLD}" "${PREP229_NEW}" PREP229_CHANGED "${PREP229_SOURCE}")
if(PREP229_CHANGED STREQUAL PREP229_SOURCE)
  message(FATAL_ERROR "PREP229 resume anchor not found")
endif()
set(PREP229_OUT "${CMAKE_CURRENT_BINARY_DIR}/prep229_input.cpp")
file(WRITE "${PREP229_OUT}" "${PREP229_CHANGED}")
add_library(prep229_input STATIC EXCLUDE_FROM_ALL "${PREP229_OUT}")
target_include_directories(prep229_input PUBLIC native/include)
target_link_libraries(prep229_input PUBLIC neuro_pearl_donor)
if(NEURO_BTROWS58)
  target_compile_definitions(prep229_input PRIVATE NEURO_BTROWS58=1)
endif()
add_executable(prep229_input_test EXCLUDE_FROM_ALL native/tests/pearl_input_test.cpp)
target_include_directories(prep229_input_test PRIVATE native)
target_link_libraries(prep229_input_test PRIVATE prep229_input neuro_fullk_reference neuro_fullk_warp)
add_executable(prep229_bt_cache_test EXCLUDE_FROM_ALL native/tests/pearl_bt_cache_test.cpp)
target_include_directories(prep229_bt_cache_test PRIVATE native)
target_link_libraries(prep229_bt_cache_test PRIVATE prep229_input)
add_executable(prep229_original_bench EXCLUDE_FROM_ALL "${CMAKE_CURRENT_LIST_DIR}/bench.cpp")
target_link_libraries(prep229_original_bench PRIVATE neuro_pearl_input)
add_executable(prep229_candidate_bench EXCLUDE_FROM_ALL "${CMAKE_CURRENT_LIST_DIR}/bench.cpp")
target_link_libraries(prep229_candidate_bench PRIVATE prep229_input)
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
             "${PREP229_ADAPTER}" "${CMAKE_CURRENT_LIST_DIR}/worker.cmake")

# This include is evaluated before the top-level C++ standard is set.
foreach(t IN ITEMS prep229_input prep229_input_test prep229_bt_cache_test
                   prep229_original_bench prep229_candidate_bench)
  set_target_properties(${t} PROPERTIES CXX_STANDARD 17 CXX_STANDARD_REQUIRED YES)
endforeach()
