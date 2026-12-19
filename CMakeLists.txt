cmake_minimum_required(VERSION 3.24)
project(neuro LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
option(NEURO_BUILD_CPU_CHECKS "Build offline CPU component checks" ON)
option(NEURO_ENABLE_CUDA "Build bounded CUDA arithmetic kernels and probes (not a miner)" OFF)
option(NEURO_ENABLE_PROOF "Build real Pearl proof tools and bounded loopback host integration" OFF)
option(NEURO_GB202GEO1 "Build the isolated 1536x6016 GB202 experiment" OFF)
option(NEURO_ROWUPLOAD37 "Experiment with a pinned host row in the single compact CUDA path" OFF)
if(NEURO_ROWUPLOAD37 AND (NOT NEURO_ENABLE_CUDA OR NEURO_GB202GEO1))
  message(FATAL_ERROR "NEURO_ROWUPLOAD37 requires CUDA and the standard compact geometry")
endif()
option(NEURO_FUSEWIDTH38 "Use two K stripes in the isolated compact packed A experiment" OFF)
if(NEURO_FUSEWIDTH38 AND (NOT NEURO_ENABLE_CUDA OR NEURO_GB202GEO1 OR NEURO_ROWUPLOAD37))
  message(FATAL_ERROR "NEURO_FUSEWIDTH38 requires CUDA, standard geometry and the unmodified upload path")
endif()
option(NEURO_BTVIEW41 "Borrow cached Bt for compact packing on a device miss" OFF)
if(NEURO_BTVIEW41 AND (NOT NEURO_ENABLE_CUDA OR NEURO_GB202GEO1 OR NEURO_ROWUPLOAD37 OR NEURO_FUSEWIDTH38))
  message(FATAL_ERROR "NEURO_BTVIEW41 requires the standard CUDA profile without other upload experiments")
endif()
option(NEURO_STOREC42 "Specialize compact full-K launches that omit the optional C matrix" OFF)
if(NEURO_STOREC42 AND (NOT NEURO_ENABLE_CUDA OR NEURO_GB202GEO1 OR NEURO_ROWUPLOAD37 OR NEURO_FUSEWIDTH38 OR NEURO_BTVIEW41))
  message(FATAL_ERROR "NEURO_STOREC42 requires the standard CUDA profile without other panel experiments")
endif()
option(NEURO_PININDEX44 "Use a pinned index destination for controlled compact winners" OFF)
if(NEURO_PININDEX44 AND (NOT NEURO_ENABLE_CUDA OR NEURO_GB202GEO1 OR NEURO_ROWUPLOAD37
    OR NEURO_FUSEWIDTH38 OR NEURO_BTVIEW41 OR NEURO_STOREC42))
  message(FATAL_ERROR "NEURO_PININDEX44 requires the standard CUDA profile without other panel experiments")
endif()
option(NEURO_BTFRAG45 "Consume one packed Bt fragment at a time in the compact full-K kernel" OFF)
if(NEURO_BTFRAG45 AND (NOT NEURO_ENABLE_CUDA OR NEURO_GB202GEO1 OR NEURO_ROWUPLOAD37
    OR NEURO_FUSEWIDTH38 OR NEURO_BTVIEW41 OR NEURO_STOREC42 OR NEURO_PININDEX44))
  message(FATAL_ERROR "NEURO_BTFRAG45 requires the standard CUDA profile without other panel experiments")
endif()
option(NEURO_AFRAG46 "Consume one packed A fragment at a time in the compact full-K kernel" OFF)
if(NEURO_AFRAG46 AND (NOT NEURO_ENABLE_CUDA OR NEURO_GB202GEO1 OR NEURO_ROWUPLOAD37
    OR NEURO_FUSEWIDTH38 OR NEURO_BTVIEW41 OR NEURO_STOREC42 OR NEURO_PININDEX44 OR NEURO_BTFRAG45))
  message(FATAL_ERROR "NEURO_AFRAG46 requires the standard CUDA profile without other panel experiments")
endif()
option(NEURO_EXPERIMENTAL_PROOF_WORKER "Expose the experimental proof worker in the real CLI" OFF)
if(NEURO_EXPERIMENTAL_PROOF_WORKER)
  if(NOT NEURO_ENABLE_PROOF)
    message(FATAL_ERROR "NEURO_EXPERIMENTAL_PROOF_WORKER requires NEURO_ENABLE_PROOF=ON")
  endif()
  if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux")
    message(FATAL_ERROR "NEURO_EXPERIMENTAL_PROOF_WORKER requires the Linux proof service")
  endif()
endif()
if(NEURO_GB202GEO1)
  if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux" OR NOT CMAKE_CXX_COMPILER_ID STREQUAL "GNU")
    message(FATAL_ERROR "NEURO_GB202GEO1 supports only the isolated Linux/GCC experiment")
  endif()
  if(NOT NEURO_ENABLE_PROOF)
    message(FATAL_ERROR "NEURO_GB202GEO1 requires NEURO_ENABLE_PROOF=ON")
  endif()
  if(NEURO_COMPACT_WITNESS)
    message(FATAL_ERROR "NEURO_GB202GEO1 requires the dense proof path")
  endif()
  add_compile_definitions(NEURO_GB202GEO1=1)
endif()

include(CTest)
set(CPPMINER "${CMAKE_CURRENT_SOURCE_DIR}/upstream/cppminer")
include(cmake/Blake3.cmake)
find_package(Threads REQUIRED)
find_package(Python3 3.11 REQUIRED COMPONENTS Interpreter)

# Preserve the reference checkout. The explicit bounded copy excludes only the
# legacy asynchronous reader, which this project's event loop never starts.
set(bounded_donor "${CMAKE_CURRENT_BINARY_DIR}/bounded-donor")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
  "${CMAKE_SOURCE_DIR}/tools/prepare_bounded_pool.py"
  "${CMAKE_SOURCE_DIR}/patches/cppminer-bounded-pool.patch"
  "${CPPMINER}/src/common/cp_pool.cpp")
execute_process(
  COMMAND "${Python3_EXECUTABLE}" "${CMAKE_SOURCE_DIR}/tools/prepare_bounded_pool.py"
          --output-dir "${bounded_donor}"
  WORKING_DIRECTORY "${CMAKE_SOURCE_DIR}"
  RESULT_VARIABLE bounded_donor_result OUTPUT_VARIABLE bounded_donor_report
  ERROR_VARIABLE bounded_donor_error)
if(NOT bounded_donor_result EQUAL 0)
  message(FATAL_ERROR "Cannot prepare the pinned bounded donor: ${bounded_donor_report}${bounded_donor_error}")
endif()

# Preserve actual upstream hashing, noise and job-cancellation implementations.
# The bounded copy omits the legacy asynchronous reader explicitly. Keep its
# real transport/utility dependencies together so correctness does not depend
# on a linker discarding unresolved references. No stubs are used.
add_library(neuro_pearl_donor STATIC
  "${CPPMINER}/src/common/cp_noise.c"
  "${CPPMINER}/src/common/cp_job_ctrl.cpp"
  "${bounded_donor}/src/common/cp_pool.cpp"
  "${CPPMINER}/src/common/cp_pool_notify.cpp"
  "${CPPMINER}/src/common/cp_tcp.cpp"
  "${CPPMINER}/src/common/cp_json_frame.cpp"
  "${CPPMINER}/src/common/cp_util.cpp"
  "${CPPMINER}/src/common/cp_state.cpp")
target_compile_definitions(neuro_pearl_donor PRIVATE NEURO_BOUNDED_HOST=1)
target_include_directories(neuro_pearl_donor PUBLIC "${CPPMINER}/include")
target_link_libraries(neuro_pearl_donor PUBLIC neuro_blake3 Threads::Threads)
set_target_properties(neuro_pearl_donor PROPERTIES C_STANDARD 11 C_STANDARD_REQUIRED ON)
if(MSVC)
  target_compile_options(neuro_pearl_donor PRIVATE /Gy /Gw)
  target_link_options(neuro_pearl_donor INTERFACE "$<HOST_LINK:LINKER:/OPT:REF>")
elseif(APPLE)
  target_compile_options(neuro_pearl_donor PRIVATE -ffunction-sections -fdata-sections)
  target_link_options(neuro_pearl_donor INTERFACE -Wl,-dead_strip)
else()
  target_compile_options(neuro_pearl_donor PRIVATE -ffunction-sections -fdata-sections)
  target_link_options(neuro_pearl_donor INTERFACE -Wl,--gc-sections)
endif()
if(WIN32)
  target_link_libraries(neuro_pearl_donor PUBLIC bcrypt ws2_32)
endif()

add_library(neuro_pearl_input STATIC native/pearl/pearl_input.cpp)
target_include_directories(neuro_pearl_input PUBLIC native/include)
target_link_libraries(neuro_pearl_input PUBLIC neuro_pearl_donor)
option(NEURO_BTROWS58 "Use the existing host workers for compact Bt rows" OFF)
if(NEURO_BTROWS58)
  target_compile_definitions(neuro_pearl_input PRIVATE NEURO_BTROWS58=1)
endif()

add_library(neuro_fullk_reference STATIC native/reference/fullk_reference.cpp)
target_include_directories(neuro_fullk_reference PUBLIC native/include native)
add_library(neuro_fullk_warp STATIC native/reference/fullk_warp.cpp)
target_include_directories(neuro_fullk_warp PUBLIC native/include native)

if(NEURO_ENABLE_PROOF OR NEURO_ENABLE_CUDA)
  add_library(neuro_compute_suspend STATIC native/host/compute_suspend.cpp)
  target_include_directories(neuro_compute_suspend PUBLIC native/include)
  target_link_libraries(neuro_compute_suspend PUBLIC Threads::Threads)
endif()

if(NEURO_ENABLE_PROOF)
  include(cmake/Proof.cmake)
endif()

if(NEURO_BUILD_CPU_CHECKS)
  if(NOT EXISTS "${CPPMINER}/include/cp_config.h")
    message(FATAL_ERROR "Initialize pinned dependencies: git submodule update --init --recursive")
  endif()
  add_executable(neuro_cli_test "${CPPMINER}/tests/cp_cli_test.cpp")
  target_include_directories(neuro_cli_test PRIVATE "${CPPMINER}/include")
  add_test(NAME neuro_cli COMMAND neuro_cli_test)

  add_executable(neuro_protocol_test
    "${CPPMINER}/tests/cp_pool_protocol_test.cpp"
    "${CPPMINER}/src/common/cp_json_frame.cpp"
    "${CPPMINER}/src/common/cp_pool_notify.cpp"
    "${CPPMINER}/src/common/cp_util.cpp"
    "${CPPMINER}/src/common/cp_state.cpp")
  target_include_directories(neuro_protocol_test PRIVATE "${CPPMINER}/include")
  if(WIN32)
    target_link_libraries(neuro_protocol_test PRIVATE bcrypt ws2_32)
  endif()
  add_test(NAME neuro_protocol COMMAND neuro_protocol_test)

  add_executable(neuro_mma_layout_test native/tests/mma_layout_test.cpp)
  target_include_directories(neuro_mma_layout_test PRIVATE native/include)
  add_test(NAME neuro_mma_layout COMMAND neuro_mma_layout_test)

  add_executable(neuro_fullk_test native/tests/fullk_test.cpp)
  target_link_libraries(neuro_fullk_test PRIVATE neuro_fullk_reference neuro_fullk_warp)
  add_test(NAME neuro_fullk COMMAND neuro_fullk_test)

  add_executable(neuro_blake3_vectors_test native/tests/blake3_vectors_test.cpp)
  target_include_directories(neuro_blake3_vectors_test PRIVATE native)
  target_link_libraries(neuro_blake3_vectors_test PRIVATE neuro_blake3)
  add_test(NAME neuro_blake3_vectors COMMAND neuro_blake3_vectors_test)

  add_executable(neuro_noise_row_test native/tests/noise_row_test.cpp)
  target_include_directories(neuro_noise_row_test PRIVATE native/include "${CPPMINER}/include")
  target_link_libraries(neuro_noise_row_test PRIVATE neuro_pearl_input neuro_blake3)
  add_test(NAME neuro_noise_row COMMAND neuro_noise_row_test)

  add_executable(neuro_pearl_alignment_test native/tests/pearl_alignment_test.cpp)
  target_link_libraries(neuro_pearl_alignment_test PRIVATE neuro_pearl_donor)
  add_test(NAME neuro_pearl_alignment COMMAND neuro_pearl_alignment_test)

  add_executable(neuro_pearl_input_test native/tests/pearl_input_test.cpp)
  target_link_libraries(neuro_pearl_input_test PRIVATE neuro_pearl_input
    neuro_fullk_reference neuro_fullk_warp)
  add_test(NAME neuro_pearl_input COMMAND neuro_pearl_input_test)

  add_executable(neuro_pearl_bt_cache_test native/tests/pearl_bt_cache_test.cpp)
  target_link_libraries(neuro_pearl_bt_cache_test PRIVATE neuro_pearl_input)
  add_test(NAME neuro_pearl_bt_cache COMMAND neuro_pearl_bt_cache_test)
  if(NEURO_BTROWS58 AND CMAKE_SYSTEM_NAME STREQUAL "Linux"
      AND CMAKE_CXX_COMPILER_ID STREQUAL "GNU" AND NOT CMAKE_INTERPROCEDURAL_OPTIMIZATION)
    add_executable(neuro_pearl_bt_rows_test native/tests/pearl_bt_rows_test.cpp)
    target_link_libraries(neuro_pearl_bt_rows_test PRIVATE neuro_pearl_input)
    target_link_options(neuro_pearl_bt_rows_test PRIVATE
      -Wl,--wrap=_ZNSt6thread20hardware_concurrencyEv,--wrap=pearl_build_perm_pairs_b,--wrap=pearl_fuse_noise_row_b_buf)
    foreach(cores IN ITEMS 1 2 3 4)
      add_test(NAME neuro_pearl_bt_rows_${cores} COMMAND neuro_pearl_bt_rows_test ${cores})
      set_tests_properties(neuro_pearl_bt_rows_${cores} PROPERTIES TIMEOUT 30)
    endforeach()
  endif()

  # Explicit interval only. Ordinary ctest does not run it.
  add_executable(neuro_pearl_prepare_bench native/tests/pearl_prepare_bench.cpp)
  target_link_libraries(neuro_pearl_prepare_bench PRIVATE neuro_pearl_input)

  # This limited probe uses GCC LTO to omit unused noise/SIMD dependencies.
  # It does not replace a full build of CPPminer or the Rust proof library.
  if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU" AND UNIX AND NOT APPLE)
    add_executable(neuro_math_probe native/tests/cppminer_math_probe.cpp
      "${CPPMINER}/src/cpu/gemm/case33_gemm_xor.cpp"
      "${CPPMINER}/src/cpu/gemm/case33_cpu_features.cpp")
    target_include_directories(neuro_math_probe PRIVATE
      "${CPPMINER}/include" "${CPPMINER}/src/cpu/gemm")
    target_compile_options(neuro_math_probe PRIVATE -O2 -flto -ffunction-sections -fdata-sections)
    target_link_options(neuro_math_probe PRIVATE -flto -Wl,--gc-sections)
    add_test(NAME neuro_math COMMAND neuro_math_probe)

    # Build the donor differential as one LTO unit; unused donor noise/SIMD
    # paths must not be replaced by successful-looking stubs.
    add_executable(neuro_fullk_upstream_test native/tests/fullk_upstream_test.cpp
      native/reference/fullk_reference.cpp native/reference/fullk_warp.cpp
      "${CPPMINER}/src/cpu/gemm/case33_gemm_xor.cpp"
      "${CPPMINER}/src/cpu/gemm/case33_cpu_features.cpp")
    target_include_directories(neuro_fullk_upstream_test PRIVATE native/include native
      "${CPPMINER}/include" "${CPPMINER}/src/cpu/gemm")
    target_compile_options(neuro_fullk_upstream_test PRIVATE -O2 -flto -ffunction-sections -fdata-sections)
    target_link_options(neuro_fullk_upstream_test PRIVATE -flto -Wl,--gc-sections)
    add_test(NAME neuro_fullk_upstream COMMAND neuro_fullk_upstream_test)

    add_executable(neuro_pearl_upstream_test native/tests/pearl_upstream_test.cpp
      native/reference/fullk_reference.cpp native/reference/fullk_warp.cpp
      "${CPPMINER}/src/cpu/gemm/case33_gemm_xor.cpp"
      "${CPPMINER}/src/cpu/gemm/case33_cpu_features.cpp")
    target_include_directories(neuro_pearl_upstream_test PRIVATE native/include native
      "${CPPMINER}/include" "${CPPMINER}/src/cpu/gemm")
    target_compile_options(neuro_pearl_upstream_test PRIVATE -O2 -flto -ffunction-sections -fdata-sections)
    target_link_options(neuro_pearl_upstream_test PRIVATE -flto -Wl,--gc-sections)
    target_link_libraries(neuro_pearl_upstream_test PRIVATE neuro_pearl_input)
    add_test(NAME neuro_pearl_upstream COMMAND neuro_pearl_upstream_test)
  else()
    message(STATUS "GCC/Linux LTO math probe omitted; other CPU checks remain available")
  endif()
endif()

if(NEURO_ENABLE_CUDA)
  # CUDA 12.8+ knows sm_120. Do not silently substitute a datacenter Blackwell target.
  if(NOT DEFINED CMAKE_CUDA_ARCHITECTURES)
    set(CMAKE_CUDA_ARCHITECTURES 120)
  endif()
  enable_language(CUDA)
  if(CMAKE_CUDA_COMPILER_VERSION VERSION_LESS 12.8)
    message(FATAL_ERROR "RTX 50 target requires CUDA Toolkit 12.8 or newer")
  endif()
  add_executable(neuro_mma_probe native/cuda/mma_probe.cu)
  target_include_directories(neuro_mma_probe PRIVATE native/include)
  set_target_properties(neuro_mma_probe PROPERTIES CUDA_STANDARD 17 CUDA_STANDARD_REQUIRED ON)

  add_library(neuro_fullk_cuda STATIC native/cuda/fullk_kernel.cu)
  target_include_directories(neuro_fullk_cuda PUBLIC native/include)
  if(NEURO_BTFRAG45)
    target_compile_definitions(neuro_fullk_cuda PRIVATE NEURO_BTFRAG45=1)
  endif()
  if(NEURO_AFRAG46)
    target_compile_definitions(neuro_fullk_cuda PRIVATE NEURO_AFRAG46=1)
  endif()
  set_target_properties(neuro_fullk_cuda PROPERTIES CUDA_STANDARD 17 CUDA_STANDARD_REQUIRED ON)

  add_executable(neuro_fullk_probe native/cuda/fullk_probe.cu)
  target_link_libraries(neuro_fullk_probe PRIVATE neuro_fullk_cuda neuro_fullk_reference)
  if(NEURO_STOREC42)
    target_compile_definitions(neuro_fullk_cuda PRIVATE NEURO_STOREC42=1)
    target_compile_definitions(neuro_fullk_probe PRIVATE NEURO_STOREC42=1)
  endif()
  set_target_properties(neuro_fullk_probe PROPERTIES CUDA_STANDARD 17 CUDA_STANDARD_REQUIRED ON)
  # This mode rejects malformed calls before any CUDA runtime call. Actual GPU
  # execution remains explicit; ordinary ctest does not initialize a device.
  add_test(NAME neuro_fullk_host_validation COMMAND neuro_fullk_probe --host-validation)

  option(NEURO_GB202_PROBE "Build the isolated SM120 diagnostic" OFF)
  if(NEURO_GB202_PROBE)
    add_executable(neuro_gb202_probe native/cuda/gb202_probe.cu)
    target_include_directories(neuro_gb202_probe PRIVATE native/include)
    target_compile_options(neuro_gb202_probe PRIVATE -Xptxas=-v)
    set_target_properties(neuro_gb202_probe PROPERTIES CUDA_STANDARD 17 CUDA_STANDARD_REQUIRED ON)
    add_test(NAME neuro_gb202_host COMMAND neuro_gb202_probe --host-only)

    # Two explicitly compiled variants of the same kernel in one process.
    add_library(neuro_gb202_o1 OBJECT native/cuda/fullk_kernel.cu)
    target_compile_definitions(neuro_gb202_o1 PRIVATE NEURO_GB202_O1_OBJECT=1)
    target_compile_options(neuro_gb202_o1 PRIVATE -Xptxas=-v,-O1)
    add_executable(neuro_gb202_ptxas_pair native/cuda/gb202_probe.cu
      $<TARGET_OBJECTS:neuro_gb202_o1>)
    target_compile_definitions(neuro_gb202_ptxas_pair PRIVATE NEURO_GB202_PTXAS_PAIR=1)
    target_compile_options(neuro_gb202_ptxas_pair PRIVATE -Xptxas=-v,-O3)
    foreach(target IN ITEMS neuro_gb202_o1 neuro_gb202_ptxas_pair)
      target_include_directories(${target} PRIVATE native/include)
      set_target_properties(${target} PROPERTIES CUDA_STANDARD 17 CUDA_STANDARD_REQUIRED ON)
    endforeach()
    add_test(NAME neuro_gb202_pair_host COMMAND neuro_gb202_ptxas_pair --host-only)

    # The S2/S3 pair lives under the probe option; its macro is private to this
    # translation unit so the production kernel and both earlier probes stay
    # unchanged. Both variants use -O3 and write the full transcript.
    add_executable(neuro_gb202_stripe_pair native/cuda/gb202_probe.cu)
    target_compile_definitions(neuro_gb202_stripe_pair PRIVATE NEURO_GB202_STRIPE_PAIR=1)
    target_compile_options(neuro_gb202_stripe_pair PRIVATE -Xptxas=-v,-O3)
    target_include_directories(neuro_gb202_stripe_pair PRIVATE native/include)
    set_target_properties(neuro_gb202_stripe_pair PROPERTIES CUDA_STANDARD 17 CUDA_STANDARD_REQUIRED ON)
    add_test(NAME neuro_gb202_stripe_pair_host COMMAND neuro_gb202_stripe_pair --host-only)
  endif()

  add_executable(neuro_pearl_probe native/cuda/pearl_probe.cu)
  target_link_libraries(neuro_pearl_probe PRIVATE neuro_fullk_cuda
    neuro_fullk_reference neuro_pearl_input)
  set_target_properties(neuro_pearl_probe PROPERTIES CUDA_STANDARD 17 CUDA_STANDARD_REQUIRED ON)

  add_library(neuro_noise_cuda STATIC native/cuda/noise_fuse.cu)
  if(NEURO_FUSEWIDTH38)
    target_compile_definitions(neuro_noise_cuda PRIVATE NEURO_FUSEWIDTH38=1)
  endif()
  target_include_directories(neuro_noise_cuda PUBLIC native/include native/cuda)
  set_target_properties(neuro_noise_cuda PROPERTIES CUDA_STANDARD 17 CUDA_STANDARD_REQUIRED ON)

  add_executable(neuro_noise_probe native/cuda/noise_probe.cu)
  target_include_directories(neuro_noise_probe PRIVATE native/include native/cuda "${CPPMINER}/include")
  target_link_libraries(neuro_noise_probe PRIVATE neuro_noise_cuda neuro_fullk_cuda
    neuro_fullk_reference neuro_pearl_input)
  set_target_properties(neuro_noise_probe PROPERTIES CUDA_STANDARD 17 CUDA_STANDARD_REQUIRED ON)

  add_library(neuro_mining_cuda STATIC native/cuda/mining_cuda.cu native/cuda/jackpot.cu)
  if(NEURO_ROWUPLOAD37)
    target_compile_definitions(neuro_mining_cuda PRIVATE NEURO_ROWUPLOAD37=1)
  endif()
  if(NEURO_BTVIEW41)
    target_compile_definitions(neuro_mining_cuda PRIVATE NEURO_BTVIEW41=1)
  endif()
  if(NEURO_PININDEX44)
    target_compile_definitions(neuro_mining_cuda PRIVATE NEURO_PININDEX44=1)
    if(TARGET neuro_miner)
      target_compile_definitions(neuro_miner PRIVATE NEURO_PININDEX44=1)
    endif()
  endif()
  target_include_directories(neuro_mining_cuda PUBLIC native/include native/cuda)
  target_link_libraries(neuro_mining_cuda PUBLIC neuro_fullk_cuda neuro_noise_cuda neuro_pearl_input neuro_compute_suspend)
  set_target_properties(neuro_mining_cuda PROPERTIES CUDA_STANDARD 17 CUDA_STANDARD_REQUIRED ON)

  add_executable(neuro_attempt_cuda_bench native/cuda/attempt_cuda_bench.cu)
  if(NEURO_PININDEX44)
    target_compile_definitions(neuro_attempt_cuda_bench PRIVATE NEURO_PININDEX44=1)
  endif()
  target_include_directories(neuro_attempt_cuda_bench PRIVATE native/include "${CPPMINER}/include")
  target_link_libraries(neuro_attempt_cuda_bench PRIVATE neuro_mining_cuda neuro_pearl_input)
  set_target_properties(neuro_attempt_cuda_bench PROPERTIES CUDA_STANDARD 17 CUDA_STANDARD_REQUIRED ON)
  # Exercises real host preparation and fixed expected outputs inside the CUDA
  # executable. Actual GPU launches remain explicit, outside ordinary CTest.
  add_test(NAME neuro_pearl_host_preparation COMMAND neuro_pearl_probe --host-only)

  if(NEURO_ENABLE_PROOF)
    add_executable(neuro_pool_replay_client_cuda native/host/pool_replay_client.cpp)
    target_compile_definitions(neuro_pool_replay_client_cuda PRIVATE NEURO_REPLAY_CUDA=1)
    target_link_libraries(neuro_pool_replay_client_cuda PRIVATE neuro_pool_wire neuro_mining_cuda)

    add_executable(neuro_mining_cuda_host_test native/tests/mining_cuda_host_test.cpp)
    target_link_libraries(neuro_mining_cuda_host_test PRIVATE neuro_mining_cuda)
    add_test(NAME neuro_mining_cuda_host_boundary COMMAND neuro_mining_cuda_host_test)

    if(TARGET neuro_miner)
      target_link_libraries(neuro_miner PRIVATE neuro_mining_cuda)
      target_compile_definitions(neuro_miner PRIVATE NEURO_MINER_CUDA=1)
    endif()
  endif()
endif()

if(NEURO_GB202GEO1 AND NEURO_ENABLE_CUDA)
  foreach(target IN ITEMS neuro_fullk_cuda neuro_noise_cuda neuro_mining_cuda)
    target_compile_options(${target} PRIVATE -Xptxas=-v)
  endforeach()
endif()

if(NEURO_GB202GEO1 AND NEURO_BUILD_CPU_CHECKS)
  if(NOT NEURO_ENABLE_CUDA)
    add_executable(neuro_gb202geo1_cache_test tools/experiments/gb202/geo1_cache.cpp)
    target_include_directories(neuro_gb202geo1_cache_test PRIVATE native)
    target_link_libraries(neuro_gb202geo1_cache_test PRIVATE
      neuro_pearl_input neuro_fullk_reference neuro_fullk_warp)
    add_test(NAME neuro_gb202geo1_cache COMMAND neuro_gb202geo1_cache_test)
    set_tests_properties(neuro_gb202geo1_cache PROPERTIES TIMEOUT 120)

    foreach(probe IN ITEMS switch lease prefix ready readyrec)
      set(geo1_probe neuro_gb202geo1_${probe})
      add_executable(${geo1_probe}_test tools/experiments/gb202/geo1_${probe}.cpp)
      target_include_directories(${geo1_probe}_test PRIVATE native)
      target_compile_options(${geo1_probe}_test PRIVATE -Wall -Wextra -Werror)
      if(probe STREQUAL "readyrec")
        target_link_libraries(${geo1_probe}_test PRIVATE neuro_miner_ledger)
      else()
        target_link_libraries(${geo1_probe}_test PRIVATE neuro_mining_job)
      endif()
      add_test(NAME ${geo1_probe} COMMAND ${geo1_probe}_test)
      set_tests_properties(${geo1_probe} PROPERTIES TIMEOUT 60)
    endforeach()
    unset(geo1_probe)

    # Linker probes are private to the Linux/GCC CPU experiment.
    foreach(probe IN ITEMS readyengine missgate ackfail)
      add_executable(neuro_gb202geo1_${probe}_test tools/experiments/gb202/geo1_${probe}.cpp)
      target_compile_options(neuro_gb202geo1_${probe}_test PRIVATE -Wall -Wextra -Werror)
      target_link_libraries(neuro_gb202geo1_${probe}_test PRIVATE neuro_miner_engine)
      if(probe STREQUAL "ackfail")
        target_link_options(neuro_gb202geo1_${probe}_test PRIVATE
          "LINKER:--wrap=_ZN5neuro4host11MinerLedger15reserve_attemptEmjb")
      else()
        target_link_options(neuro_gb202geo1_${probe}_test PRIVATE
          "LINKER:--wrap=_ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE"
          "LINKER:--wrap=_ZN5neuro4host11MinerLedger15lose_connectionEm")
      endif()
      add_test(NAME neuro_gb202geo1_${probe} COMMAND neuro_gb202geo1_${probe}_test)
      set_tests_properties(neuro_gb202geo1_${probe} PROPERTIES TIMEOUT 60)
    endforeach()

    # Separate CPU-only loopback experiment. Keep the existing replay gate intact.
    add_executable(neuro_gb202_dual_replay EXCLUDE_FROM_ALL native/host/pool_replay_client.cpp)
    target_compile_definitions(neuro_gb202_dual_replay PRIVATE NEURO_GB202_DUAL_REPLAY=1)
    target_link_libraries(neuro_gb202_dual_replay PRIVATE neuro_pool_wire)
  endif()

  add_executable(neuro_gb202geo1_arithmetic_test native/tests/gb202geo1_arithmetic_test.cpp
    native/reference/fullk_reference.cpp native/reference/fullk_warp.cpp
    "${CPPMINER}/src/cpu/gemm/case33_gemm_xor.cpp"
    "${CPPMINER}/src/cpu/gemm/case33_cpu_features.cpp")
  target_include_directories(neuro_gb202geo1_arithmetic_test PRIVATE native native/include
    "${CPPMINER}/include" "${CPPMINER}/src/cpu/gemm")
  target_compile_options(neuro_gb202geo1_arithmetic_test PRIVATE -O2 -flto -ffunction-sections -fdata-sections)
  target_link_options(neuro_gb202geo1_arithmetic_test PRIVATE -flto -Wl,--gc-sections)
  add_test(NAME neuro_gb202geo1_arithmetic COMMAND neuro_gb202geo1_arithmetic_test)
  set_tests_properties(neuro_gb202geo1_arithmetic PROPERTIES TIMEOUT 600)

  add_executable(neuro_gb202geo1_test native/tests/gb202geo1_test.cpp)
  target_include_directories(neuro_gb202geo1_test PRIVATE native native/include)
  target_link_libraries(neuro_gb202geo1_test PRIVATE neuro_miner_ledger neuro_fullk_reference)
  add_test(NAME neuro_gb202geo1_proof COMMAND neuro_gb202geo1_test)
  set_tests_properties(neuro_gb202geo1_proof PROPERTIES TIMEOUT 120 ENVIRONMENT "RAYON_NUM_THREADS=2")
  set(geo1_check "${CMAKE_SOURCE_DIR}/native/tests/gb202geo1_check.py")
  add_test(NAME neuro_gb202geo1_restart COMMAND "${Python3_EXECUTABLE}" -IB "${geo1_check}"
    --native $<TARGET_FILE:neuro_gb202geo1_test> --replay $<TARGET_FILE:neuro_pool_replay_client>)
  set(NEURO_GB202_REFERENCE "" CACHE FILEPATH "Pinned pearl-proof-check for offline GEO1 verification")
  if(NEURO_GB202_REFERENCE)
    add_test(NAME neuro_gb202geo1_reference COMMAND "${Python3_EXECUTABLE}" -IB "${geo1_check}"
      --native $<TARGET_FILE:neuro_gb202geo1_test> --build-report "${NEURO_PROOF_BUILD_REPORT}"
      --reference "${NEURO_GB202_REFERENCE}")
    set_tests_properties(neuro_gb202geo1_reference PROPERTIES TIMEOUT 120 ENVIRONMENT "RAYON_NUM_THREADS=2")
  endif()
endif()
