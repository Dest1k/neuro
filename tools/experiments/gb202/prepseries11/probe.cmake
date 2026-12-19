# Opt-in Linux CPU instrumentation for the stock narrow deferred preparation path.
function(prepseries11_tests)
  if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux" OR
     NOT CMAKE_CXX_COMPILER_ID MATCHES "^(GNU|Clang)$" OR CMAKE_INTERPROCEDURAL_OPTIMIZATION)
    message(FATAL_ERROR "PREPSERIES11 requires Linux, GNU-compatible link wrappers and no LTO")
  endif()
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  add_executable(prepseries11_probe EXCLUDE_FROM_ALL "${src}/probe.cpp")
  target_include_directories(prepseries11_probe PRIVATE native)
  target_link_libraries(prepseries11_probe PRIVATE neuro_pearl_input neuro_blake3)
  target_link_options(prepseries11_probe PRIVATE
    "LINKER:--wrap=pearl_fill_random_a_row"
    "LINKER:--wrap=pearl_matrix_hash_digest"
    "LINKER:--wrap=pearl_matrix_hash_from_cvs"
    "LINKER:--wrap=blake3_hash_many"
    "LINKER:--wrap=pearl_job_key"
    "LINKER:--wrap=pearl_derive_noise_seeds"
    "LINKER:--wrap=pearl_keyed_digest_int8"
    "LINKER:--wrap=pearl_build_perm_pairs_b"
    "LINKER:--wrap=pearl_fuse_noise_row_b_buf")
endfunction()
cmake_language(DEFER CALL prepseries11_tests)
