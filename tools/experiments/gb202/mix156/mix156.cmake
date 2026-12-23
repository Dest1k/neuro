# SPDX-License-Identifier: MIT
include("${CMAKE_CURRENT_LIST_DIR}/../fleet146/worker.cmake")
add_executable(mix156_test EXCLUDE_FROM_ALL tools/experiments/gb202/mix156/test_mix156.cpp)
target_include_directories(mix156_test BEFORE PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/include" native)
target_link_libraries(mix156_test PRIVATE fleet146_engine)
