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
