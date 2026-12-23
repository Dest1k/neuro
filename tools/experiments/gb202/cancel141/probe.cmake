# SPDX-License-Identifier: MIT
# Patch only private copies in this build directory. Keep the original ledger
# and the CUT138 control image available for a direct comparison.
function(cancel141_copy input name change sha)
  file(SHA256 "${input}" actual)
  if(NOT actual STREQUAL sha)
    message(FATAL_ERROR "CANCEL141 requires the reviewed ${name}")
  endif()
  set(delta "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/${change}.patch")
  set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${delta}")
  execute_process(COMMAND "${BURST137_PATCH}" --batch --fuzz=0 --forward
                  -o "${CMAKE_CURRENT_BINARY_DIR}/${name}" "${input}" -i "${delta}"
                  COMMAND_ERROR_IS_FATAL ANY)
endfunction()

function(cancel141_link target unit)
  set(here "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  set(out "${CMAKE_CURRENT_BINARY_DIR}")
  file(MAKE_DIRECTORY "${out}/include/neuro")
  cancel141_copy("${CMAKE_SOURCE_DIR}/native/include/neuro/miner_ledger.hpp"
                 include/neuro/miner_ledger.hpp api 10d584bd70b43c8a6e90706cc545536aee82ab10c4a88caee628fd9ae8ed656a)
  cancel141_copy("${CMAKE_SOURCE_DIR}/native/host/miner_ledger.cpp"
                 cancel141_ledger.cpp ledger 814494a42b9d7535eb3aee3c9b760419b8c8bce2b8dfd2187e7ee4010f8aa7bf)
  cancel141_copy("${unit}" cancel141_runner.cpp runner 91af082d657836c87e3c7967531bf706216ebc6961427c9602035ab493cd1b87)
  add_library(cancel141_ledger STATIC EXCLUDE_FROM_ALL "${out}/cancel141_ledger.cpp")
  target_include_directories(cancel141_ledger PUBLIC "${out}/include" native/include)
  target_link_libraries(cancel141_ledger PUBLIC neuro_mining_job neuro_blake3)
  get_target_property(sources ${target} SOURCES)
  list(REMOVE_ITEM sources "${unit}")
  set_property(TARGET ${target} PROPERTY SOURCES "${out}/cancel141_runner.cpp" ${sources})
  target_include_directories(${target} BEFORE PRIVATE "${out}/include")
  target_link_libraries(${target} PRIVATE cancel141_ledger)
  if(NOT NEURO_ENABLE_CUDA)
    foreach(check IN ITEMS mixed suffix)
      add_executable(cancel141_${check} EXCLUDE_FROM_ALL "${here}/test_${check}.cpp")
      target_link_libraries(cancel141_${check} PRIVATE cancel141_ledger)
    endforeach()
    target_link_options(cancel141_suffix PRIVATE -Wl,--wrap=rename,--wrap=fsync)
    add_executable(cancel141_existing EXCLUDE_FROM_ALL native/tests/miner_ledger_test.cpp)
    target_link_libraries(cancel141_existing PRIVATE cancel141_ledger)
  endif()
endfunction()
