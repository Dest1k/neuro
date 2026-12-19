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
  add_custom_target(stagehold28_generate DEPENDS "${copy}")
  foreach(ledger IN ITEMS stagehold28_ledger stagedefer30_ledger_0 stagedefer30_ledger_1)
    add_library(${ledger} OBJECT EXCLUDE_FROM_ALL "${copy}")
    add_dependencies(${ledger} stagehold28_generate)
    target_compile_definitions(${ledger} PRIVATE STAGEENGINE27=1)
    target_include_directories(${ledger} PRIVATE "${stage}")
    target_link_libraries(${ledger} PRIVATE neuro_mining_job neuro_blake3)
  endforeach()
  foreach(mode IN ITEMS 0 1)
    set(control stagehold28_${mode})
    set(trial stagedefer30_${mode})
    foreach(t IN ITEMS ${control} ${trial})
      add_executable(${t} EXCLUDE_FROM_ALL "${src}/probe.cpp")
      add_dependencies(${t} gap_engine)
      target_compile_definitions(${t} PRIVATE WITH_WORKER=1)
      target_include_directories(${t} PRIVATE native/host "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
      target_link_options(${t} PRIVATE "$<TARGET_PROPERTY:rollwake15_probe,LINK_OPTIONS>"
        "LINKER:--wrap=_ZN5neuro4host11MinerLedger5claimERKNS0_3JobEbb")
    endforeach()
    target_compile_definitions(${control} PRIVATE STAGEHOLD28=${mode})
    target_link_libraries(${control} PRIVATE stagehold28_ledger neuro_miner_engine)
    target_compile_definitions(stagedefer30_ledger_${mode} PUBLIC STAGEDEFER30=${mode})
    target_compile_definitions(${trial} PRIVATE STAGEHOLD28=1)
    target_link_libraries(${trial} PRIVATE stagedefer30_ledger_${mode} neuro_miner_engine)
  endforeach()
endfunction()
cmake_language(DEFER CALL stagehold28_tests)
