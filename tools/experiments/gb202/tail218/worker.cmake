# SPDX-License-Identifier: MIT
include("${CMAKE_CURRENT_LIST_DIR}/../settle166/worker.cmake")

function(tail218_worker)
  if(NOT NEURO_ENABLE_CUDA)
    add_executable(tail218_test EXCLUDE_FROM_ALL "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/test_tail.cpp")
    target_include_directories(tail218_test BEFORE PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/include" native)
    target_link_libraries(tail218_test PRIVATE fleet146_engine)
  endif()
endfunction()
cmake_language(DEFER CALL tail218_worker)
