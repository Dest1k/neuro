# SPDX-License-Identifier: MIT
# Opt-in only. Configure in a fresh directory, separate from PROFILE212.
include("${CMAKE_CURRENT_LIST_DIR}/../profile212/worker.cmake")

function(bins248_worker)
  set(here "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  set(out "${CMAKE_CURRENT_BINARY_DIR}")
  set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
    "${here}/generate248.py" "${here}/journal248.hpp"
    "${here}/../profile212/stages.hpp" "${here}/../profile212/stage_probe.hpp")
  get_target_property(src fleet146_engine SOURCES)
  if(NOT "${out}/fleet146_ledger.cpp" IN_LIST src)
    message(FATAL_ERROR "Unexpected PROFILE212 ledger translation unit")
  endif()
  execute_process(COMMAND "${py212}" -IBS "${here}/generate248.py" "${out}"
                  COMMAND_ERROR_IS_FATAL ANY)
  list(REMOVE_ITEM src "${out}/fleet146_ledger.cpp")
  set(dir "${out}/bins248-src")
  set_property(TARGET fleet146_engine PROPERTY SOURCES "${dir}/bins248_ledger.cpp" ${src})
  foreach(t fleet146_engine neuro_mining_job neuro_mining_cuda)
    target_include_directories(${t} BEFORE PRIVATE "${dir}")
  endforeach()
  set_target_properties(fleet146_miner PROPERTIES OUTPUT_NAME bins248_miner)
endfunction()
cmake_language(DEFER CALL bins248_worker)
