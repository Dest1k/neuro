# Bounded lifecycle and real loopback wire integration. Called from proof mode.
# The base donor archive already contains the genuine transport/utility code.
# Its generated bounded copy excludes the unused asynchronous reader.

add_library(neuro_mining_job STATIC native/host/mining_job.cpp)
target_include_directories(neuro_mining_job PUBLIC native/include)
target_link_libraries(neuro_mining_job PUBLIC neuro_pearl_proof neuro_compute_suspend Threads::Threads)

add_library(neuro_search_journal STATIC native/host/search_journal.cpp)
target_include_directories(neuro_search_journal PUBLIC native/include)
target_link_libraries(neuro_search_journal PUBLIC neuro_mining_job neuro_blake3)

add_library(neuro_pool_wire STATIC native/host/pool_wire.cpp)
target_include_directories(neuro_pool_wire PUBLIC native/include)
target_link_libraries(neuro_pool_wire PUBLIC neuro_mining_job neuro_search_journal)

add_executable(neuro_pool_replay_client native/host/pool_replay_client.cpp)
target_link_libraries(neuro_pool_replay_client PRIVATE neuro_pool_wire)

add_library(neuro_miner_ledger STATIC native/host/miner_ledger.cpp)
target_include_directories(neuro_miner_ledger PUBLIC native/include)
target_link_libraries(neuro_miner_ledger PUBLIC neuro_mining_job neuro_blake3)

add_library(neuro_pool_session STATIC native/host/pool_session.cpp)
target_include_directories(neuro_pool_session PUBLIC native/include)
target_link_libraries(neuro_pool_session PUBLIC neuro_pool_wire)
if(WIN32)
  target_link_libraries(neuro_pool_session PUBLIC ws2_32 secur32 crypt32)
elseif(CMAKE_SYSTEM_NAME STREQUAL "Linux")
  find_package(OpenSSL 1.1.1 QUIET)
  if(OpenSSL_FOUND)
    target_compile_definitions(neuro_pool_session PRIVATE NEURO_OPENSSL=1)
    target_link_libraries(neuro_pool_session PRIVATE OpenSSL::SSL OpenSSL::Crypto)
  endif()
endif()

add_library(neuro_miner_engine STATIC native/host/miner_engine.cpp native/host/inference_gate.cpp)
target_include_directories(neuro_miner_engine PUBLIC native/include)
target_link_libraries(neuro_miner_engine PUBLIC neuro_miner_ledger neuro_pool_session)

option(NEURO_BTENGINE57 "Service HOLD during synchronous controlled panel preparation" OFF)
if(NEURO_BTENGINE57)
  if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux")
    message(FATAL_ERROR "NEURO_BTENGINE57 requires Linux")
  endif()
  target_compile_definitions(neuro_miner_engine PRIVATE NEURO_BTENGINE57=1)
endif()

option(NEURO_PIPE_WAKE "Experiment with descriptor readiness during Linux NIF1 HOLD" OFF)
if(NEURO_PIPE_WAKE)
  if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux")
    message(FATAL_ERROR "NEURO_PIPE_WAKE requires Linux ppoll")
  endif()
  target_compile_definitions(neuro_miner_engine PRIVATE NEURO_PIPE_WAKE=1)
endif()

option(NEURO_PIPE_RECHECK "Recheck Linux NIF1 before the next claim after a reported miss" OFF)
if(NEURO_PIPE_RECHECK)
  if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux")
    message(FATAL_ERROR "NEURO_PIPE_RECHECK requires Linux")
  endif()
  target_compile_definitions(neuro_miner_engine PRIVATE NEURO_PIPE_RECHECK=1)
endif()

add_library(neuro_miner_console STATIC native/host/miner_console.cpp native/host/miner_telemetry.cpp)
target_link_libraries(neuro_miner_console PUBLIC neuro_miner_engine)
add_executable(neuro_miner native/host/neuro_miner.cpp)
target_link_libraries(neuro_miner PRIVATE neuro_miner_console)
if(NEURO_EXPERIMENTAL_PROOF_WORKER)
  target_compile_definitions(neuro_miner PRIVATE NEURO_EXPERIMENTAL_PROOF_WORKER=1)
endif()
# The positive parser case must stop before device discovery in a CPU-only binary.
if(NOT NEURO_ENABLE_CUDA)
  add_test(NAME neuro_proof_cli_bounds
           COMMAND "${Python3_EXECUTABLE}" -IB "${CMAKE_SOURCE_DIR}/native/tests/proof_cli_bounds.py"
                   "$<TARGET_FILE:neuro_miner>" "$<BOOL:${NEURO_EXPERIMENTAL_PROOF_WORKER}>")
  set_tests_properties(neuro_proof_cli_bounds PROPERTIES TIMEOUT 45)
endif()
add_test(NAME neuro_miner_bounds
         COMMAND "${Python3_EXECUTABLE}" -IB "${CMAKE_SOURCE_DIR}/native/tests/miner_bounds.py"
                 "$<TARGET_FILE:neuro_miner>")
set_tests_properties(neuro_miner_bounds PROPERTIES TIMEOUT 45)
if(MSVC)
  target_compile_options(neuro_miner PRIVATE /utf-8)
  target_compile_options(neuro_miner_console PRIVATE /utf-8)
  target_compile_options(neuro_miner_engine PRIVATE /utf-8)
endif()

if(NEURO_BUILD_CPU_CHECKS)
  add_executable(neuro_search_journal_test native/tests/search_journal_test.cpp)
  target_link_libraries(neuro_search_journal_test PRIVATE neuro_search_journal)
  add_test(NAME neuro_search_journal COMMAND neuro_search_journal_test)
  set_tests_properties(neuro_search_journal PROPERTIES TIMEOUT 30)

  add_executable(neuro_mining_job_test native/tests/mining_job_test.cpp)
  target_include_directories(neuro_mining_job_test PRIVATE native)
  target_link_libraries(neuro_mining_job_test PRIVATE neuro_mining_job)
  add_test(NAME neuro_mining_job COMMAND neuro_mining_job_test)
  set_tests_properties(neuro_mining_job PROPERTIES TIMEOUT 120)

  add_executable(neuro_jackpot_test native/tests/jackpot_test.cpp)
  target_include_directories(neuro_jackpot_test PRIVATE native)
  target_link_libraries(neuro_jackpot_test PRIVATE neuro_mining_job)
  add_test(NAME neuro_jackpot COMMAND neuro_jackpot_test)
  set_tests_properties(neuro_jackpot PROPERTIES TIMEOUT 120)

  add_executable(neuro_attempt_search_test native/tests/attempt_search_test.cpp)
  target_include_directories(neuro_attempt_search_test PRIVATE native)
  target_link_libraries(neuro_attempt_search_test PRIVATE neuro_mining_job)
  add_test(NAME neuro_attempt_search COMMAND neuro_attempt_search_test)
  set_tests_properties(neuro_attempt_search PROPERTIES TIMEOUT 120)

  add_executable(neuro_compute_suspend_test native/tests/compute_suspend_test.cpp)
  target_include_directories(neuro_compute_suspend_test PRIVATE native)
  target_link_libraries(neuro_compute_suspend_test PRIVATE neuro_mining_job)
  add_test(NAME neuro_compute_suspend COMMAND neuro_compute_suspend_test)
  set_tests_properties(neuro_compute_suspend PROPERTIES TIMEOUT 60)

  add_executable(neuro_pool_wire_test native/tests/pool_wire_test.cpp)
  target_include_directories(neuro_pool_wire_test PRIVATE native)
  target_link_libraries(neuro_pool_wire_test PRIVATE neuro_pool_wire)
  add_test(NAME neuro_pool_wire COMMAND neuro_pool_wire_test)
  set_tests_properties(neuro_pool_wire PROPERTIES TIMEOUT 30)

  add_executable(neuro_miner_ledger_test native/tests/miner_ledger_test.cpp)
  target_link_libraries(neuro_miner_ledger_test PRIVATE neuro_miner_ledger)
  add_test(NAME neuro_miner_ledger COMMAND neuro_miner_ledger_test)
  set_tests_properties(neuro_miner_ledger PROPERTIES TIMEOUT 180)

  if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    add_executable(neuro_ledger_cost EXCLUDE_FROM_ALL tools/experiments/gb202/live19/ledger_cost.cpp)
    target_link_libraries(neuro_ledger_cost PRIVATE neuro_miner_ledger)
  endif()

  add_executable(neuro_inference_gate_test native/tests/inference_gate_test.cpp)
  target_link_libraries(neuro_inference_gate_test PRIVATE neuro_miner_engine)
  add_test(NAME neuro_inference_gate COMMAND neuro_inference_gate_test)
  set_tests_properties(neuro_inference_gate PROPERTIES TIMEOUT 20)
  add_test(NAME neuro_drain_wire
           COMMAND "${Python3_EXECUTABLE}" -IB "${CMAKE_SOURCE_DIR}/native/tests/drain_wire.py"
                   "$<TARGET_FILE:neuro_inference_gate_test>")
  set_tests_properties(neuro_drain_wire PROPERTIES TIMEOUT 20)
  if(NEURO_PIPE_WAKE)
    add_executable(neuro_pipe_wake_test native/tests/pipe_wake_test.cpp)
    target_link_libraries(neuro_pipe_wake_test PRIVATE neuro_miner_engine)
    target_link_options(neuro_pipe_wake_test PRIVATE "LINKER:--wrap=ppoll")
    add_test(NAME neuro_pipe_wake COMMAND neuro_pipe_wake_test)
    set_tests_properties(neuro_pipe_wake PROPERTIES TIMEOUT 10)
  endif()
  if(NEURO_PIPE_RECHECK)
    add_executable(neuro_pipe_recheck_test native/tests/pipe_recheck_test.cpp)
    target_link_libraries(neuro_pipe_recheck_test PRIVATE neuro_miner_engine)
    add_test(NAME neuro_pipe_recheck COMMAND neuro_pipe_recheck_test)
    set_tests_properties(neuro_pipe_recheck PROPERTIES TIMEOUT 10)
  endif()

  add_executable(neuro_miner_console_test native/tests/miner_console_test.cpp)
  target_link_libraries(neuro_miner_console_test PRIVATE neuro_miner_console)
  if(MSVC)
    target_compile_options(neuro_miner_console_test PRIVATE /utf-8)
  endif()
  add_test(NAME neuro_miner_console COMMAND neuro_miner_console_test)

  add_executable(neuro_miner_engine_test native/tests/miner_engine_test.cpp)
  target_include_directories(neuro_miner_engine_test PRIVATE native)
  target_link_libraries(neuro_miner_engine_test PRIVATE neuro_miner_engine)
  add_test(NAME neuro_miner_engine COMMAND neuro_miner_engine_test)
  set_tests_properties(neuro_miner_engine PROPERTIES TIMEOUT 180)

  if(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND CMAKE_CXX_COMPILER_ID MATCHES "^(GNU|Clang)$"
     AND NOT CMAKE_INTERPROCEDURAL_OPTIMIZATION)
    add_executable(neuro_rollgate_test native/tests/rollgate_test.cpp)
    target_include_directories(neuro_rollgate_test PRIVATE native)
    target_link_libraries(neuro_rollgate_test PRIVATE neuro_miner_engine)
    target_link_options(neuro_rollgate_test PRIVATE
      "LINKER:--wrap=read" "LINKER:--wrap=__read_chk" "LINKER:--wrap=fsync"
      "LINKER:--wrap=_ZN5neuro4host13InferenceGate9permittedEb"
      "LINKER:--wrap=_ZN5neuro4host13InferenceGate14admit_preparedEPl")
    add_test(NAME neuro_rollgate COMMAND neuro_rollgate_test "${CMAKE_CURRENT_BINARY_DIR}/rollgate")
    set_tests_properties(neuro_rollgate PROPERTIES TIMEOUT 60)
  endif()

  option(NEURO_TEST_PROOF_DRAIN "Check HOLD during real CPU proof processing on Linux x86-64" OFF)
  if(NEURO_TEST_PROOF_DRAIN)
    if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux" OR NOT CMAKE_SYSTEM_PROCESSOR STREQUAL "x86_64"
       OR NOT CMAKE_CXX_COMPILER_ID MATCHES "^(GNU|Clang)$" OR NEURO_ENABLE_CUDA
       OR CMAKE_INTERPROCEDURAL_OPTIMIZATION)
      message(FATAL_ERROR "proof drain requires Linux x86-64, GNU-compatible --wrap, CPU and no LTO")
    endif()
    set(drain_symbols "${CMAKE_CURRENT_BINARY_DIR}/proof_drain_symbols.hpp")
    set(drain_flags "${CMAKE_CURRENT_BINARY_DIR}/proof_drain_link.rsp")
    add_custom_command(OUTPUT "${drain_symbols}" "${drain_flags}"
      COMMAND "${CMAKE_COMMAND}" "-DNM=${CMAKE_NM}" "-DENGINE=$<TARGET_FILE:neuro_miner_engine>"
              "-DJOB=$<TARGET_FILE:neuro_mining_job>" -P "${CMAKE_SOURCE_DIR}/native/tests/proof_drain.cmake"
      DEPENDS neuro_miner_engine neuro_mining_job native/tests/proof_drain.cmake
      VERBATIM)
    add_executable(neuro_proof_drain_test native/tests/miner_engine_test.cpp "${drain_symbols}" "${drain_flags}")
    target_compile_definitions(neuro_proof_drain_test PRIVATE NEURO_TEST_PROOF_DRAIN=1)
    target_include_directories(neuro_proof_drain_test PRIVATE native "${CMAKE_CURRENT_BINARY_DIR}")
    target_link_options(neuro_proof_drain_test PRIVATE "LINKER:@${drain_flags}")
    target_link_libraries(neuro_proof_drain_test PRIVATE neuro_miner_engine)
    add_test(NAME neuro_proof_drain COMMAND neuro_proof_drain_test)
    set_tests_properties(neuro_proof_drain PROPERTIES TIMEOUT 30 ENVIRONMENT "RAYON_NUM_THREADS=2")
  endif()

  if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    add_executable(neuro_gb202_control_test native/tests/gb202_control_test.cpp)
    target_link_libraries(neuro_gb202_control_test PRIVATE neuro_miner_engine)
    add_test(NAME neuro_gb202_control COMMAND neuro_gb202_control_test)
    set_tests_properties(neuro_gb202_control PROPERTIES TIMEOUT 60)
  endif()

  if(CMAKE_SYSTEM_NAME STREQUAL "Linux" AND OpenSSL_FOUND)
    target_compile_definitions(neuro_miner_engine_test PRIVATE NEURO_TEST_OPENSSL=1)
    add_executable(neuro_pool_tls_test native/tests/pool_tls_test.cpp)
    target_link_libraries(neuro_pool_tls_test PRIVATE neuro_pool_session OpenSSL::SSL OpenSSL::Crypto Threads::Threads)
    add_test(NAME neuro_pool_tls COMMAND neuro_pool_tls_test)
    set_tests_properties(neuro_pool_tls PROPERTIES TIMEOUT 35)
  endif()
  add_executable(neuro_pool_session_test native/tests/pool_session_test.cpp)
  target_include_directories(neuro_pool_session_test PRIVATE native)
  target_link_libraries(neuro_pool_session_test PRIVATE neuro_miner_engine)
  add_test(NAME neuro_pool_session COMMAND neuro_pool_session_test)
  set_tests_properties(neuro_pool_session PROPERTIES TIMEOUT 180)
endif()
