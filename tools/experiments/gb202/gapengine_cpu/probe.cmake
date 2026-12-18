# Opt-in via CMAKE_PROJECT_neuro_INCLUDE. No default target or CTest entry.
function(gapengine_probe)
  if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux" OR NEURO_ENABLE_CUDA OR NOT NEURO_ENABLE_PROOF)
    message(FATAL_ERROR "The synthetic GAPENGINE1 probe needs Linux CPU with proof support")
  endif()
  set(fixture "${CMAKE_CURRENT_BINARY_DIR}/gapengine/fixture.hpp")
  add_custom_command(OUTPUT "${fixture}"
    COMMAND "${Python3_EXECUTABLE}" -IB "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/fixture.py"
            "${CMAKE_SOURCE_DIR}/native/tests/miner_engine_test.cpp" "${fixture}"
    DEPENDS "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/fixture.py" native/tests/miner_engine_test.cpp
    VERBATIM)
  add_executable(gap_engine EXCLUDE_FROM_ALL native/tests/gap_engine.cpp "${fixture}")
  target_include_directories(gap_engine PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
  target_link_libraries(gap_engine PRIVATE neuro_miner_engine)
endfunction()
cmake_language(DEFER CALL gapengine_probe)

function(gapfast_probes)
  foreach(name IN ITEMS probe series)
    add_executable(gap_fast_${name} EXCLUDE_FROM_ALL
      "tools/experiments/gb202/gapfast_cpu/${name}.cpp")
    add_dependencies(gap_fast_${name} gap_engine)
    target_include_directories(gap_fast_${name} PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
    target_link_libraries(gap_fast_${name} PRIVATE neuro_miner_engine)
  endforeach()
endfunction()
cmake_language(DEFER CALL gapfast_probes)
