# SPDX-License-Identifier: MIT
include("${CMAKE_CURRENT_LIST_DIR}/../settle166/worker.cmake")

function(sync221_worker)
  if(NOT NEURO_ENABLE_CUDA AND CMAKE_SYSTEM_NAME STREQUAL "Linux")
    add_executable(sync221_test EXCLUDE_FROM_ALL "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/test_sync.cpp")
    target_include_directories(sync221_test BEFORE PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/include" native)
    target_link_libraries(sync221_test PRIVATE fleet146_engine)
    target_link_options(sync221_test PRIVATE "-Wl,--wrap=fsync")
  endif()
endfunction()
cmake_language(DEFER CALL sync221_worker)
