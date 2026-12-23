# SPDX-License-Identifier: MIT
# Private controlled worker. Keep the LIVE19 reference and production targets intact.
if(NEURO_ENABLE_CUDA)
  include("${CMAKE_CURRENT_LIST_DIR}/../live19/worker.cmake")
endif()
include("${CMAKE_CURRENT_LIST_DIR}/../cancel141/probe.cmake")

function(fleet146_worker)
  if(NOT TARGET neuro_miner OR NOT CMAKE_SYSTEM_NAME STREQUAL "Linux")
    message(FATAL_ERROR "FLEET146 requires a Linux proof build")
  endif()
  set(here "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  set(out "${CMAKE_CURRENT_BINARY_DIR}")
  file(MAKE_DIRECTORY "${out}/include/neuro")
  find_program(BURST137_PATCH patch REQUIRED)
  cancel141_copy("${CMAKE_SOURCE_DIR}/native/include/neuro/miner_ledger.hpp"
                 include/neuro/miner_ledger.hpp api 10d584bd70b43c8a6e90706cc545536aee82ab10c4a88caee628fd9ae8ed656a)
  cancel141_copy("${CMAKE_SOURCE_DIR}/native/host/miner_ledger.cpp"
                 fleet146_ledger.cpp ledger 814494a42b9d7535eb3aee3c9b760419b8c8bce2b8dfd2187e7ee4010f8aa7bf)
  foreach(item IN ITEMS
    "include/neuro/inference_gate.hpp:include/neuro/inference_gate.hpp:gate_api:392b0ee0d2b5408736469021e1f48e25316a0911332b4647825da1afca5872f6"
    "host/inference_gate.cpp:fleet146_gate.cpp:gate:41b6c0eb7898761097548d25fbc55bbff0c7523fabadac0bf92dc49539ea47f6"
    "host/miner_engine.cpp:fleet146_engine.cpp:engine:1013fba6887d4ae79f02f94f80c7b89eda77caa65ff0d3d7829105b751f46ca3")
    string(REPLACE ":" ";" fields "${item}")
    list(GET fields 0 file)
    list(GET fields 1 copy)
    list(GET fields 2 patch)
    list(GET fields 3 wanted)
    set(file "${CMAKE_SOURCE_DIR}/native/${file}")
    set(patch "${here}/${patch}.patch")
    file(SHA256 "${file}" actual)
    if(NOT actual STREQUAL wanted)
      message(FATAL_ERROR "Review FLEET146 against ${file}")
    endif()
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${file}" "${patch}")
    execute_process(COMMAND "${BURST137_PATCH}" --batch --fuzz=0 --forward
                    -o "${out}/${copy}" "${file}" -i "${patch}" COMMAND_ERROR_IS_FATAL ANY)
  endforeach()
  add_library(fleet146_engine STATIC EXCLUDE_FROM_ALL "${out}/fleet146_ledger.cpp"
              "${out}/fleet146_gate.cpp" "${out}/fleet146_engine.cpp")
  target_include_directories(fleet146_engine BEFORE PUBLIC "${out}/include" native/include PRIVATE native/host)
  target_link_libraries(fleet146_engine PUBLIC neuro_mining_job neuro_blake3 neuro_pool_session)
  if(NEURO_ENABLE_CUDA)
    # live19_worker created the guarded copy before this deferred call.
    file(READ "${out}/live19_miner.cpp" unit)
    string(REPLACE "if (batch) {\n        options.result_queue_cap"
                   "if (controlled && pipe && drain_events) {\n        options.result_queue_cap"
                   unit "${unit}")
    if(NOT unit MATCHES "if \\(controlled && pipe && drain_events\\)" OR
       NOT unit MATCHES "live19::arm" OR NOT unit MATCHES "bc_exit::retire")
      message(FATAL_ERROR "Missing controlled batch or lifecycle guards")
    endif()
    file(WRITE "${out}/fleet146_miner.cpp" "${unit}")
    add_executable(fleet146_miner EXCLUDE_FROM_ALL "${out}/fleet146_miner.cpp"
                   native/host/miner_console.cpp native/host/miner_telemetry.cpp)
    target_include_directories(fleet146_miner BEFORE PRIVATE "${out}/include" "${here}/../live19" native/host)
    target_compile_definitions(fleet146_miner PRIVATE NEURO_MINER_CUDA=1)
    target_link_libraries(fleet146_miner PRIVATE fleet146_engine neuro_mining_cuda)
  else()
    add_executable(fleet146_test EXCLUDE_FROM_ALL "${here}/test_engine.cpp")
    target_include_directories(fleet146_test BEFORE PRIVATE "${out}/include" native)
    target_link_libraries(fleet146_test PRIVATE fleet146_engine)
  endif()
endfunction()
cmake_language(DEFER CALL fleet146_worker)
