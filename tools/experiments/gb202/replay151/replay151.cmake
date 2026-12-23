# SPDX-License-Identifier: MIT
include("${CMAKE_CURRENT_LIST_DIR}/../fleet146/worker.cmake")
add_executable(replay151_test EXCLUDE_FROM_ALL tools/experiments/gb202/replay151/test_replay151.cpp)
target_include_directories(replay151_test BEFORE PRIVATE "${CMAKE_CURRENT_BINARY_DIR}/include" native)
target_link_libraries(replay151_test PRIVATE fleet146_engine)
