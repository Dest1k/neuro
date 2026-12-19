# Opt-in Linux CPU probe. The link wrappers observe the stock ledger's real I/O.
include("${CMAKE_CURRENT_LIST_DIR}/../gapengine_cpu/probe.cmake")
function(claimcpu10_tests)
  if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux" OR
     NOT CMAKE_CXX_COMPILER_ID MATCHES "^(GNU|Clang)$" OR CMAKE_INTERPROCEDURAL_OPTIMIZATION)
    message(FATAL_ERROR "CLAIMCPU10 requires Linux, GNU-compatible link wrappers and no LTO")
  endif()
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  add_executable(claimcpu10_probe EXCLUDE_FROM_ALL "${src}/probe.cpp")
  add_dependencies(claimcpu10_probe gap_engine)
  target_include_directories(claimcpu10_probe PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
  target_link_libraries(claimcpu10_probe PRIVATE neuro_miner_engine)
  target_link_options(claimcpu10_probe PRIVATE
    "LINKER:--wrap=fsync" "LINKER:--wrap=write" "LINKER:--wrap=rename")
endfunction()
cmake_language(DEFER CALL claimcpu10_tests)
