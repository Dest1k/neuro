# SPDX-License-Identifier: MIT
# Apply ACTIVE209 to the same instrumented executable as B40.
include("${CMAKE_CURRENT_LIST_DIR}/../profile212/worker.cmake")

function(width219_worker)
  set(engine "${CMAKE_CURRENT_BINARY_DIR}/fleet146_engine.cpp")
  file(READ "${engine}" text)
  set(anchor "const unsigned width = options.gate->full_duty() ? 16u : 1u;")
  set(changed "const unsigned width = options.gate->full_duty() ? 32u : 1u;")
  string(FIND "${text}" "${anchor}" first)
  string(FIND "${text}" "${anchor}" last REVERSE)
  if(first LESS 0 OR NOT first EQUAL last)
    message(FATAL_ERROR "expected exactly one controlled width in PROFILE212")
  endif()
  string(REPLACE "${anchor}" "${changed}" text "${text}")
  file(WRITE "${engine}" "${text}")
  set_target_properties(fleet146_miner PROPERTIES OUTPUT_NAME width219_miner)
endfunction()
cmake_language(DEFER CALL width219_worker)
