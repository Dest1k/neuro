# SPDX-License-Identifier: MIT
# Opt-in Linux comparison. Use only a private directory with disposable journals.
function(stageworker29_targets)
  if(NOT CMAKE_SYSTEM_NAME STREQUAL "Linux" OR NOT TARGET neuro_miner)
    message(FATAL_ERROR "STAGEWORKER29 requires Linux and NEURO_ENABLE_PROOF=ON")
  endif()

  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  set(ledger_copy "${CMAKE_CURRENT_BINARY_DIR}/stageworker29_ledger.cpp")
  add_custom_command(OUTPUT "${ledger_copy}"
    COMMAND "${Python3_EXECUTABLE}" -IBS "${src}/fixture.py"
      "${CMAKE_SOURCE_DIR}/native/host/miner_ledger.cpp" "${ledger_copy}"
    DEPENDS "${src}/fixture.py" "${CMAKE_SOURCE_DIR}/native/host/miner_ledger.cpp"
    VERBATIM)
  add_custom_target(stageworker29_ledger_generate DEPENDS "${ledger_copy}")
  add_custom_target(stageworker29_pair)
  # Read after all host and optional CUDA dependencies have been attached.
  get_target_property(miner_libs neuro_miner LINK_LIBRARIES)
  foreach(variant 0 1)
    set(obj stageworker29_ledger_object_${variant})
    set(worker stageworker29_${variant})
    set(test stageworker29_ledger_test_${variant})
    add_library(${obj} OBJECT EXCLUDE_FROM_ALL "${ledger_copy}")
    add_dependencies(${obj} stageworker29_ledger_generate)
    target_compile_definitions(${obj} PRIVATE STAGEWORKER29=${variant})
    target_include_directories(${obj} PRIVATE "${src}")
    target_link_libraries(${obj} PRIVATE neuro_mining_job neuro_blake3)

    add_executable(${worker} EXCLUDE_FROM_ALL native/host/neuro_miner.cpp
      $<TARGET_OBJECTS:${obj}>)
    target_link_libraries(${worker} PRIVATE ${miner_libs})
    target_compile_definitions(${worker} PRIVATE "$<TARGET_PROPERTY:neuro_miner,COMPILE_DEFINITIONS>")

    add_executable(${test} EXCLUDE_FROM_ALL native/tests/miner_ledger_test.cpp
      $<TARGET_OBJECTS:${obj}>)
    target_link_libraries(${test} PRIVATE neuro_mining_job neuro_blake3)
    foreach(target IN ITEMS ${worker} ${test})
      target_link_options(${target} PRIVATE "LINKER:-Map,$<TARGET_FILE:${target}>.map")
    endforeach()
    add_dependencies(stageworker29_pair ${worker} ${test})
  endforeach()
endfunction()
cmake_language(DEFER CALL stageworker29_targets)
