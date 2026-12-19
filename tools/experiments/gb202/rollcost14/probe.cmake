# Opt-in paired CPU measurement of the integrated permitted(bool) path.
include("${CMAKE_CURRENT_LIST_DIR}/../proofwork_cpu/probe.cmake")
function(rollcost14_tests)
  if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux" OR
     NOT CMAKE_CXX_COMPILER_ID MATCHES "^(GNU|Clang)$" OR CMAKE_INTERPROCEDURAL_OPTIMIZATION)
    message(FATAL_ERROR "ROLLCOST14 requires Linux, GNU-compatible link wrappers and no LTO")
  endif()
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  add_executable(rollcost14_probe EXCLUDE_FROM_ALL "${src}/probe.cpp")
  add_dependencies(rollcost14_probe gap_engine)
  target_compile_definitions(rollcost14_probe PRIVATE WITH_WORKER=1)
  target_include_directories(rollcost14_probe PRIVATE native/host "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
  target_link_libraries(rollcost14_probe PRIVATE neuro_miner_engine)
  target_link_options(rollcost14_probe PRIVATE
    "LINKER:--wrap=read" "LINKER:--wrap=__read_chk" "LINKER:--wrap=fsync"
    "LINKER:--wrap=_ZN5neuro4host13InferenceGate9permittedEb"
    "LINKER:--wrap=_ZN5neuro4host13InferenceGate14admit_preparedEPl")
endfunction()
cmake_language(DEFER CALL rollcost14_tests)
