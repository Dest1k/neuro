# SPDX-License-Identifier: MIT
# An isolated, fixed-duration profile. Retain the short worker and its sources.
include("${CMAKE_CURRENT_LIST_DIR}/../settle166/worker.cmake")

function(bounded193_worker)
  if(NOT NEURO_ENABLE_CUDA)
    return()
  endif()
  set(here "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  set(out "${CMAKE_CURRENT_BINARY_DIR}")
  set(timer "${here}/../live19/lifetime.hpp")
  set(unit "${out}/fleet146_miner.cpp")
  set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${timer}")
  file(SHA256 "${unit}" unit_sha)
  file(SHA256 "${timer}" timer_sha)
  if(NOT unit_sha STREQUAL "f92b9f466a4cf2dbb027c745f376f2c01af1d3c8dda4e87cd8f54008f8081e3a"
     OR NOT timer_sha STREQUAL "71845fbe77b2fb1c5e4be50b4db5a12cb6dd8a22c133653b23609c7d9f91d35d")
    message(FATAL_ERROR "Unexpected SETTLE166 entry point or independent timer")
  endif()
  file(READ "${unit}" source)
  file(READ "${timer}" alarm)
  string(REPLACE "max_seconds < 1 || max_seconds > 40" "max_seconds != 94"
                 source "${source}")
  string(REPLACE "\"lifetime.hpp\"" "\"bounded193_lifetime.hpp\"" source "${source}")
  string(REPLACE "budget{{0, 0}, {45, 0}}" "budget{{0, 0}, {99, 0}}" alarm "${alarm}")
  if(NOT source MATCHES "max_seconds != 94" OR NOT source MATCHES "bounded193_lifetime.hpp"
     OR NOT alarm MATCHES "99, 0")
    message(FATAL_ERROR "Incomplete steady lifetime contract")
  endif()
  file(WRITE "${out}/bounded193_lifetime.hpp" "${alarm}")
  file(WRITE "${unit}" "${source}")
  set_target_properties(fleet146_miner PROPERTIES OUTPUT_NAME bounded193_miner)
endfunction()
cmake_language(DEFER CALL bounded193_worker)
