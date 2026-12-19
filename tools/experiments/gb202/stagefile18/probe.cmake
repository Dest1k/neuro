# Linux CPU experiment. No changes to the production library or worker.
function(stagefile18_tests)
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  set(copy "${CMAKE_CURRENT_BINARY_DIR}/stagefile18_ledger.cpp")
  add_custom_command(OUTPUT "${copy}"
    COMMAND "${Python3_EXECUTABLE}" -IBS "${src}/fixture.py"
      "${CMAKE_SOURCE_DIR}/native/host/miner_ledger.cpp" "${copy}"
    DEPENDS "${src}/fixture.py" native/host/miner_ledger.cpp VERBATIM)
  add_executable(stagefile18 EXCLUDE_FROM_ALL "${copy}" "${src}/probe.cpp")
  target_include_directories(stagefile18 PRIVATE "${src}" native/tests)
  target_link_libraries(stagefile18 PRIVATE neuro_mining_job neuro_blake3)
endfunction()
cmake_language(DEFER CALL stagefile18_tests)
