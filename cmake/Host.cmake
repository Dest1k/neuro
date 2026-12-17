# Bounded lifecycle and real loopback wire integration. Called from proof mode.
# The base donor archive already contains the genuine transport/utility code.
# Its generated bounded copy excludes the unused asynchronous reader.

add_library(neuro_mining_job STATIC native/host/mining_job.cpp native/host/compute_suspend.cpp)
target_include_directories(neuro_mining_job PUBLIC native/include)
target_link_libraries(neuro_mining_job PUBLIC neuro_pearl_proof Threads::Threads)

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
endif()

add_library(neuro_miner_engine STATIC native/host/miner_engine.cpp)
target_include_directories(neuro_miner_engine PUBLIC native/include)
target_link_libraries(neuro_miner_engine PUBLIC neuro_miner_ledger neuro_pool_session)

add_library(neuro_miner_console STATIC native/host/miner_console.cpp native/host/miner_telemetry.cpp)
target_link_libraries(neuro_miner_console PUBLIC neuro_miner_engine)
add_executable(neuro_miner native/host/neuro_miner.cpp)
target_link_libraries(neuro_miner PRIVATE neuro_miner_console)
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

  add_executable(neuro_pool_session_test native/tests/pool_session_test.cpp)
  target_include_directories(neuro_pool_session_test PRIVATE native)
  target_link_libraries(neuro_pool_session_test PRIVATE neuro_miner_engine)
  add_test(NAME neuro_pool_session COMMAND neuro_pool_session_test)
  set_tests_properties(neuro_pool_session PROPERTIES TIMEOUT 180)
endif()
