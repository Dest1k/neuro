# Opt-in paired CPU measurement of the integrated permitted(bool) path.
include("${CMAKE_CURRENT_LIST_DIR}/../proofwork_cpu/probe.cmake")
function(rollwake15_tests)
  if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux" OR
     NOT CMAKE_CXX_COMPILER_ID MATCHES "^(GNU|Clang)$" OR CMAKE_INTERPROCEDURAL_OPTIMIZATION)
    message(FATAL_ERROR "ROLLWAKE15 requires Linux, GNU-compatible link wrappers and no LTO")
  endif()
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  add_executable(rollwake15_probe EXCLUDE_FROM_ALL "${src}/probe.cpp")
  add_dependencies(rollwake15_probe gap_engine)
  target_compile_definitions(rollwake15_probe PRIVATE WITH_WORKER=1)
  target_include_directories(rollwake15_probe PRIVATE native/host "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
  target_link_libraries(rollwake15_probe PRIVATE neuro_miner_engine)
  target_link_options(rollwake15_probe PRIVATE
    "LINKER:--wrap=read" "LINKER:--wrap=__read_chk" "LINKER:--wrap=fsync"
    "LINKER:--wrap=_ZN5neuro4host13InferenceGate9permittedEb"
    "LINKER:--wrap=_ZN5neuro4host13InferenceGate14admit_preparedEPl"
    "LINKER:--wrap=_ZN5neuro4host13InferenceGate4waitERKSt6atomicIbE")
endfunction()
cmake_language(DEFER CALL rollwake15_tests)

# Use a common claim barrier for both builds. A staged file may already be
# durable by the time the compute thread asks for the next series.
function(stagehold28_tests)
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  set(stage "${src}/../stagefile18")
  set(copy "${CMAKE_CURRENT_BINARY_DIR}/stagehold28_ledger.cpp")
  add_custom_command(OUTPUT "${copy}"
    COMMAND "${Python3_EXECUTABLE}" -IBS "${stage}/fixture.py"
      "${CMAKE_SOURCE_DIR}/native/host/miner_ledger.cpp" "${copy}"
    DEPENDS "${stage}/fixture.py" native/host/miner_ledger.cpp VERBATIM)
  add_library(stagehold28_ledger OBJECT EXCLUDE_FROM_ALL "${copy}")
  target_compile_definitions(stagehold28_ledger PRIVATE STAGEENGINE27=1)
  target_include_directories(stagehold28_ledger PRIVATE "${stage}")
  target_link_libraries(stagehold28_ledger PRIVATE neuro_mining_job neuro_blake3)
  foreach(mode IN ITEMS 0 1)
    set(t "stagehold28_${mode}")
    add_executable(${t} EXCLUDE_FROM_ALL "${src}/probe.cpp")
    add_dependencies(${t} gap_engine)
    target_compile_definitions(${t} PRIVATE WITH_WORKER=1 STAGEHOLD28=${mode})
    target_include_directories(${t} PRIVATE native/host "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
    target_link_libraries(${t} PRIVATE stagehold28_ledger neuro_miner_engine)
    target_link_options(${t} PRIVATE "$<TARGET_PROPERTY:rollwake15_probe,LINK_OPTIONS>"
      "LINKER:--wrap=_ZN5neuro4host11MinerLedger5claimERKNS0_3JobEbb")
  endforeach()
endfunction()
cmake_language(DEFER CALL stagehold28_tests)
