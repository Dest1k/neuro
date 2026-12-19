# Optional CPU experiment only. Use the same probe and wrappers for both arms.
include("${CMAKE_CURRENT_LIST_DIR}/../proofwork_cpu/probe.cmake")
function(proofcache_tests)
  if(NEURO_COMPACT_WITNESS)
    message(FATAL_ERROR "Proof cache comparison requires the standard witness path")
  endif()
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  add_executable(proofcache_direct EXCLUDE_FROM_ALL "${src}/cache.cpp")
  target_link_libraries(proofcache_direct PRIVATE neuro_pearl_proof)

  add_executable(proofcache_prewarm EXCLUDE_FROM_ALL
    "${src}/../proofwork_cpu/probe.cpp" "${src}/prewarm_wrap.cpp")
  add_dependencies(proofcache_prewarm gap_engine)
  target_include_directories(proofcache_prewarm PRIVATE native/host "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
  target_link_libraries(proofcache_prewarm PRIVATE neuro_miner_engine)
  set(issuer "_ZN5neuro4host11Coordinator15run_with_workerERKNS0_6TicketERKSt5arrayIhLm32EEjRKSt8functionIFNS_5fullk6ResultERKNSA_5InputEEERKS9_IFvNS0_5StageES4_EEbRKS9_IFbvEEPNS0_11ProofWorkerE")
  target_compile_definitions(proofcache_prewarm PRIVATE WITH_WORKER=1 PROOFCACHE_ISSUER="${issuer}")
  target_link_options(proofcache_prewarm PRIVATE
    "$<TARGET_PROPERTY:proofwork_probe,LINK_OPTIONS>" "-Wl,--wrap=${issuer}")
  add_custom_target(proofcache_build DEPENDS proofwork_probe proofcache_direct proofcache_prewarm)
endfunction()
cmake_language(DEFER CALL proofcache_tests)
