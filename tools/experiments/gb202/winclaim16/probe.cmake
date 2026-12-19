# Opt in only. Link the same ledger as the standard recovery tests.
function(winclaim16_tests)
  add_executable(winclaim16 EXCLUDE_FROM_ALL native/tests/winclaim16.cpp)
  target_link_libraries(winclaim16 PRIVATE neuro_miner_ledger)
endfunction()
cmake_language(DEFER CALL winclaim16_tests)
