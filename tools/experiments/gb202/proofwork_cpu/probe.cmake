# Optional CPU-only regression suite. The fixture extracts ScriptPool from the
# existing engine tests. The wrappers observe real proof calls, never fake them.
include("${CMAKE_CURRENT_LIST_DIR}/../gapengine_cpu/probe.cmake")
function(proofwork_tests)
  if(NOT CMAKE_SYSTEM_PROCESSOR STREQUAL "x86_64" OR
     NOT CMAKE_CXX_COMPILER_ID MATCHES "^(GNU|Clang)$" OR CMAKE_INTERPROCEDURAL_OPTIMIZATION)
    message(FATAL_ERROR "Proof worker tests require Linux x86-64, GNU-compatible --wrap and no LTO")
  endif()
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  foreach(name IN ITEMS boundaries probe expired)
    set(test "proofwork_${name}")
    add_executable(${test} EXCLUDE_FROM_ALL "${src}/${name}.cpp")
    target_include_directories(${test} PRIVATE native/host "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
    target_link_libraries(${test} PRIVATE neuro_miner_engine)
    if(NOT name STREQUAL "boundaries")
      add_dependencies(${test} gap_engine)
      target_compile_definitions(${test} PRIVATE WITH_WORKER=1)
      target_link_options(${test} PRIVATE
        -Wl,--wrap=read,--wrap=__read_chk,--wrap=_ZN5neuro4host12ComputeLeaseD1Ev
        -Wl,--wrap=cp_proof_build,--wrap=cp_proof_verify)
    endif()
  endforeach()
  add_custom_target(proofwork_build DEPENDS proofwork_probe proofwork_boundaries proofwork_expired)
endfunction()
cmake_language(DEFER CALL proofwork_tests)
