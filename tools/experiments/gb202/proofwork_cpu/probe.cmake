# Optional CPU-only regression suite. The fixture extracts ScriptPool from the
# existing engine tests. The wrappers observe real proof calls, never fake them.
include("${CMAKE_CURRENT_LIST_DIR}/../gapengine_cpu/probe.cmake")
option(NEURO_PREHOLD_DIRECT "Exercise the synchronous issuer without a proof worker" OFF)
function(proofwork_tests)
  if(NOT CMAKE_SYSTEM_PROCESSOR STREQUAL "x86_64" OR
     NOT CMAKE_CXX_COMPILER_ID MATCHES "^(GNU|Clang)$" OR CMAKE_INTERPROCEDURAL_OPTIMIZATION)
    message(FATAL_ERROR "Proof worker tests require Linux x86-64, GNU-compatible --wrap and no LTO")
  endif()
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  foreach(name IN ITEMS boundaries probe expired trim trim_trial trim_ordered prehold)
    set(test "proofwork_${name}")
    add_executable(${test} EXCLUDE_FROM_ALL "${src}/${name}.cpp")
    target_include_directories(${test} PRIVATE native/host "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
    target_link_libraries(${test} PRIVATE neuro_miner_engine)
    if(name STREQUAL "trim")
      target_link_options(${test} PRIVATE
        -Wl,--wrap=_ZNSt6chrono3_V212steady_clock3nowEv,--wrap=_ZNSt6chrono3_V212system_clock3nowEv,--wrap=poll)
    elseif(name MATCHES "^trim_")
      target_link_options(${test} PRIVATE -Wl,--wrap=cp_proof_verify)
      if(name STREQUAL "trim_trial")
        target_link_options(${test} PRIVATE
          -Wl,--wrap=read,--wrap=__read_chk,--wrap=_ZN5neuro4host12ComputeLeaseD1Ev)
      endif()
    elseif(name STREQUAL "prehold")
      if(NEURO_PREHOLD_DIRECT)
        target_compile_definitions(${test} PRIVATE NEURO_PREHOLD_DIRECT=1)
      endif()
      add_dependencies(${test} gap_engine)
      target_compile_definitions(${test} PRIVATE WITH_WORKER=1)
      target_link_options(${test} PRIVATE
        -Wl,--wrap=read,--wrap=__read_chk,--wrap=pearl_job_key,--wrap=blake3_hasher_update,--wrap=pearl_build_perm_pairs_b,--wrap=_Znwm
        -Wl,--wrap=_ZN5neuro4host13InferenceGate14admit_preparedEPl)
    elseif(NOT name STREQUAL "boundaries")
      add_dependencies(${test} gap_engine)
      target_compile_definitions(${test} PRIVATE WITH_WORKER=1)
      target_link_options(${test} PRIVATE
        -Wl,--wrap=read,--wrap=__read_chk,--wrap=_ZN5neuro4host12ComputeLeaseD1Ev
        -Wl,--wrap=_ZNSo5flushEv
        -Wl,--wrap=_ZN5neuro5pearl23materialize_proof_panelERNS0_13PreparedInputEii
        -Wl,--wrap=cp_proof_build,--wrap=cp_proof_verify)
    endif()
  endforeach()
  add_custom_target(proofwork_build DEPENDS proofwork_probe proofwork_boundaries proofwork_expired proofwork_trim proofwork_prehold)
  add_custom_target(prooftrim_comparison DEPENDS proofwork_trim_trial proofwork_trim_ordered)
endfunction()
cmake_language(DEFER CALL proofwork_tests)
