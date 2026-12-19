# SPDX-License-Identifier: MIT
# ZEROFULL63 candidate build fragment. Include only explicitly, for example:
#   -DCMAKE_PROJECT_neuro_INCLUDE=/absolute/path/to/candidate.cmake
#
# The fragment changes one translation unit of neuro_pearl_donor only:
# donor cp_noise.c is replaced by the prepared export.c, which includes the
# same pinned cp_noise.c and the ZEROSEED55 reset units. Changing the target's
# sources and adding its private include paths are deferred until the end of
# configuration so the stock target definitions are already present.

function(neuro_zerofull63_apply)
    set(zerofull63_dir "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
    if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux")
        message(FATAL_ERROR "ZEROFULL63 requires Linux")
    endif()
    if(NOT CMAKE_C_COMPILER_ID STREQUAL "GNU" OR
       NOT CMAKE_CXX_COMPILER_ID STREQUAL "GNU")
        message(FATAL_ERROR
            "ZEROFULL63 requires GCC for C and C++ "
            "(got ${CMAKE_C_COMPILER_ID} ${CMAKE_C_COMPILER_VERSION} and "
            "${CMAKE_CXX_COMPILER_ID} ${CMAKE_CXX_COMPILER_VERSION})")
    endif()
    if(CMAKE_C_COMPILER_VERSION VERSION_LESS 13 OR
       CMAKE_C_COMPILER_VERSION VERSION_GREATER_EQUAL 14 OR
       CMAKE_CXX_COMPILER_VERSION VERSION_LESS 13 OR
       CMAKE_CXX_COMPILER_VERSION VERSION_GREATER_EQUAL 14)
        message(FATAL_ERROR
            "ZEROFULL63 requires GCC 13 for C and C++ "
            "(got ${CMAKE_C_COMPILER_VERSION} and ${CMAKE_CXX_COMPILER_VERSION})")
    endif()

    foreach(required_target IN ITEMS neuro_pearl_donor neuro_pearl_input neuro_miner)
        if(NOT TARGET "${required_target}")
            message(FATAL_ERROR
                "ZEROFULL63: required target '${required_target}' is missing")
        endif()
    endforeach()

    get_target_property(donor_type neuro_pearl_donor TYPE)
    if(NOT donor_type STREQUAL "STATIC_LIBRARY")
        message(FATAL_ERROR
            "ZEROFULL63: neuro_pearl_donor must be a STATIC library, got '${donor_type}'")
    endif()
    get_target_property(miner_type neuro_miner TYPE)
    if(NOT miner_type STREQUAL "EXECUTABLE")
        message(FATAL_ERROR
            "ZEROFULL63: neuro_miner must be an executable, got '${miner_type}'")
    endif()
    get_target_property(input_links neuro_pearl_input LINK_LIBRARIES)
    if(NOT "neuro_pearl_donor" IN_LIST input_links)
        message(FATAL_ERROR
            "ZEROFULL63: neuro_pearl_input no longer links neuro_pearl_donor")
    endif()

    get_target_property(donor_sources neuro_pearl_donor SOURCES)
    if(NOT donor_sources)
        message(FATAL_ERROR "ZEROFULL63: neuro_pearl_donor has no source list")
    endif()

    set(export_source "${zerofull63_dir}/export.c")
    set(donor_noise "${CMAKE_SOURCE_DIR}/upstream/cppminer/src/common/cp_noise.c")
    if(NOT EXISTS "${export_source}")
        message(FATAL_ERROR "ZEROFULL63: missing prepared source '${export_source}'")
    endif()
    if(NOT EXISTS "${donor_noise}")
        message(FATAL_ERROR "ZEROFULL63: missing donor source '${donor_noise}'")
    endif()
    get_filename_component(export_source "${export_source}" ABSOLUTE)
    get_filename_component(donor_noise "${donor_noise}" ABSOLUTE)

    set(donor_noise_matches 0)
    set(all_cp_noise_sources 0)
    set(all_export_sources 0)
    set(replacement_sources "")
    foreach(source IN LISTS donor_sources)
        get_filename_component(source_abs "${source}" ABSOLUTE BASE_DIR "${CMAKE_SOURCE_DIR}")
        get_filename_component(source_name "${source_abs}" NAME)
        if(source_name STREQUAL "cp_noise.c")
            math(EXPR all_cp_noise_sources "${all_cp_noise_sources} + 1")
        endif()
        if(source_name STREQUAL "export.c")
            math(EXPR all_export_sources "${all_export_sources} + 1")
        endif()
        if(source_abs STREQUAL donor_noise)
            math(EXPR donor_noise_matches "${donor_noise_matches} + 1")
            list(APPEND replacement_sources "${export_source}")
        else()
            list(APPEND replacement_sources "${source}")
        endif()
    endforeach()
    if(NOT donor_noise_matches EQUAL 1 OR NOT all_cp_noise_sources EQUAL 1)
        message(FATAL_ERROR
            "ZEROFULL63: expected exactly one donor cp_noise.c '${donor_noise}' "
            "in neuro_pearl_donor SOURCES; found ${all_cp_noise_sources} cp_noise.c "
            "and ${donor_noise_matches} matching the pinned path")
    endif()
    if(all_export_sources GREATER 0)
        message(FATAL_ERROR
            "ZEROFULL63: neuro_pearl_donor already has an export.c source")
    endif()

    set(adapter "${CMAKE_SOURCE_DIR}/native/pearl/pearl_input.cpp")
    get_target_property(adapter_sources neuro_pearl_input SOURCES)
    if(NOT adapter_sources STREQUAL "native/pearl/pearl_input.cpp")
        message(FATAL_ERROR "ZEROFULL63: unexpected adapter source")
    endif()
    # Do not silently measure a stock adapter linked with an unused exporter.
    file(SHA256 "${adapter}" adapter_sha)
    if(NOT adapter_sha STREQUAL "b574863ccd059aabafcb90069028f604a8bd39821fc7bca271ca5e4fb2a7352b")
        message(FATAL_ERROR "ZEROFULL63: expected adapter.patch on the 2186d89 base")
    endif()
    set_property(TARGET neuro_pearl_donor PROPERTY SOURCES ${replacement_sources})
    set_property(SOURCE "${export_source}" APPEND PROPERTY INCLUDE_DIRECTORIES
                 "${CMAKE_SOURCE_DIR}/upstream/cppminer/src/common")
    target_include_directories(neuro_pearl_input PRIVATE "${zerofull63_dir}")
endfunction()

# CMAKE_PROJECT_neuro_INCLUDE is processed immediately after project(). Defer
# until all stock targets and their source lists have been configured.
cmake_language(DEFER CALL neuro_zerofull63_apply)
