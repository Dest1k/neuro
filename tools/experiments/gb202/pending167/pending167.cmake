# SPDX-License-Identifier: MIT
add_executable(pending167_test tools/experiments/gb202/pending167/test_pending167.cpp)
target_include_directories(pending167_test PRIVATE native)
target_link_libraries(pending167_test PRIVATE neuro_miner_engine)
