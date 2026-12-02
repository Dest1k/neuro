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
endif()
