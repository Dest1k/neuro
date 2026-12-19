# Linux CPU experiment. No changes to the production library or worker.
function(stagefile18_tests)
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  set(copy "${CMAKE_CURRENT_BINARY_DIR}/stagefile18_ledger.cpp")
  add_custom_command(OUTPUT "${copy}"
    COMMAND "${Python3_EXECUTABLE}" -IBS "${src}/fixture.py"
      "${CMAKE_SOURCE_DIR}/native/host/miner_ledger.cpp" "${copy}"
    DEPENDS "${src}/fixture.py" native/host/miner_ledger.cpp VERBATIM)
  if(NEURO_STAGEPREP24)
    set(probe stageprep24)
  else()
    set(probe stagefile18)
  endif()
  add_executable(${probe} EXCLUDE_FROM_ALL "${copy}" "${src}/probe.cpp")
  if(NEURO_STAGEPREP24)
    target_compile_definitions(stageprep24 PRIVATE STAGEPREP24=1)
  endif()
  target_include_directories(${probe} PRIVATE "${src}" native/tests)
  target_link_libraries(${probe} PRIVATE neuro_mining_job neuro_blake3)
endfunction()
cmake_language(DEFER CALL stagefile18_tests)
