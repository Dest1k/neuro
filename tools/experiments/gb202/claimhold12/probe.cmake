# Opt-in Linux CPU HOLD/ledger experiment using the existing engine fixture.
include("${CMAKE_CURRENT_LIST_DIR}/../proofwork_cpu/probe.cmake")
function(claimhold12_tests)
  if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux" OR
     NOT CMAKE_CXX_COMPILER_ID MATCHES "^(GNU|Clang)$" OR CMAKE_INTERPROCEDURAL_OPTIMIZATION)
    message(FATAL_ERROR "CLAIMHOLD12 requires Linux, GNU-compatible link wrappers and no LTO")
  endif()
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  add_executable(claimhold12_probe EXCLUDE_FROM_ALL "${src}/probe.cpp")
  add_dependencies(claimhold12_probe gap_engine)
  target_compile_definitions(claimhold12_probe PRIVATE WITH_WORKER=1)
  target_include_directories(claimhold12_probe PRIVATE native/host "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
  target_link_libraries(claimhold12_probe PRIVATE neuro_miner_engine)
  target_link_options(claimhold12_probe PRIVATE
    "LINKER:--wrap=read" "LINKER:--wrap=__read_chk" "LINKER:--wrap=fsync"
    "LINKER:--wrap=_ZN5neuro4host13InferenceGate9permittedEv")
endfunction()
cmake_language(DEFER CALL claimhold12_tests)
