# Opt-in CPU probe. Both instrumented engines live in the build tree.
function(batchwidth19_tests)
  if(NEURO_ENABLE_CUDA OR NOT NEURO_ENABLE_PROOF OR NEURO_PIPE_WAKE OR NEURO_PIPE_RECHECK)
    message(FATAL_ERROR "BATCHWIDTH19 expects the default CPU engine with proof support")
  endif()
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  set(engine "${CMAKE_SOURCE_DIR}/native/host/miner_engine.cpp")
  set(dir "${CMAKE_CURRENT_BINARY_DIR}")
  add_custom_command(OUTPUT "${dir}/width1.cpp" "${dir}/width32.cpp"
    COMMAND "${Python3_EXECUTABLE}" -IBS "${src}/fixture.py" "${engine}" "${dir}"
    DEPENDS "${src}/fixture.py" "${engine}" VERBATIM)
  add_library(batchwidth19_probe OBJECT EXCLUDE_FROM_ALL "${src}/probe.cpp")
  target_include_directories(batchwidth19_probe PRIVATE native native/tests)
  target_link_libraries(batchwidth19_probe PRIVATE neuro_miner_ledger neuro_pool_session)
  foreach(width IN ITEMS 1 32)
    set(t batchwidth19_${width})
    add_executable(${t} EXCLUDE_FROM_ALL $<TARGET_OBJECTS:batchwidth19_probe>
      "${dir}/width${width}.cpp" native/host/inference_gate.cpp)
    target_include_directories(${t} PRIVATE "${src}" native/host native/include)
    target_link_libraries(${t} PRIVATE neuro_miner_ledger neuro_pool_session)
  endforeach()
endfunction()
cmake_language(DEFER CALL batchwidth19_tests)
