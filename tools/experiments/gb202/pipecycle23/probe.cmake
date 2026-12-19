# Build FORCESTAMP73=0/1 in a disposable copy, preserving native sources.
include("${CMAKE_CURRENT_LIST_DIR}/../proofwork_cpu/probe.cmake")
function(pipecycle23_tests)
  if(NOT DEFINED NEURO_FORCESTAMP73 OR
     (NOT NEURO_FORCESTAMP73 STREQUAL "0" AND NOT NEURO_FORCESTAMP73 STREQUAL "1"))
    message(FATAL_ERROR "PIPECYCLE23 requires NEURO_FORCESTAMP73=0 or 1")
  endif()
  if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux" OR
     NOT CMAKE_CXX_COMPILER_ID MATCHES "^(GNU|Clang)$" OR CMAKE_INTERPROCEDURAL_OPTIMIZATION)
    message(FATAL_ERROR "PIPECYCLE23 requires Linux, GNU-compatible wrappers and no LTO")
  endif()
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  set(patched "${CMAKE_CURRENT_BINARY_DIR}/forcestamp/native/host/inference_gate.cpp")
  add_custom_command(OUTPUT "${patched}"
    COMMAND "${CMAKE_COMMAND}" -E make_directory "${CMAKE_CURRENT_BINARY_DIR}/forcestamp/native/host"
    COMMAND "${CMAKE_COMMAND}" -E copy "${CMAKE_SOURCE_DIR}/native/host/inference_gate.cpp" "${patched}"
    COMMAND "${CMAKE_COMMAND}" -E chdir "${CMAKE_CURRENT_BINARY_DIR}/forcestamp" git apply "${src}/../forcestamp73/forcestamp.patch"
    DEPENDS native/host/inference_gate.cpp "${src}/../forcestamp73/forcestamp.patch"
    VERBATIM)
  add_library(cycle_inference_gate STATIC "${patched}")
  target_include_directories(cycle_inference_gate PUBLIC native/include)
  target_compile_definitions(cycle_inference_gate PRIVATE NEURO_FORCESTAMP73=${NEURO_FORCESTAMP73})
  target_link_libraries(cycle_inference_gate PUBLIC neuro_mining_job neuro_blake3)
  add_library(cycle_engine STATIC native/host/miner_engine.cpp)
  target_include_directories(cycle_engine PUBLIC native/include)
  target_link_libraries(cycle_engine PUBLIC cycle_inference_gate neuro_miner_ledger neuro_pool_session)
  add_executable(pipecycle23_probe EXCLUDE_FROM_ALL "${src}/probe.cpp")
  add_dependencies(pipecycle23_probe gap_engine)
  target_include_directories(pipecycle23_probe PRIVATE native/host "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
  target_compile_definitions(pipecycle23_probe PRIVATE NEURO_FORCESTAMP73=${NEURO_FORCESTAMP73})
  target_link_libraries(pipecycle23_probe PRIVATE cycle_engine)
  add_executable(pipecycle23_gate_test EXCLUDE_FROM_ALL native/tests/inference_gate_test.cpp)
  target_link_libraries(pipecycle23_gate_test PRIVATE cycle_engine)
endfunction()
cmake_language(DEFER CALL pipecycle23_tests)
