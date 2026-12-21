# Opt-in experiment in a separate build directory. No production source edits.
function(live19_worker)
  if(NOT TARGET neuro_miner OR NOT NEURO_ENABLE_CUDA OR NOT NEURO_ENABLE_PROOF
     OR NOT CMAKE_SYSTEM_NAME STREQUAL "Linux"
     OR NOT CMAKE_CUDA_ARCHITECTURES STREQUAL "120-real"
     OR NOT CMAKE_CUDA_RUNTIME_LIBRARY STREQUAL "Static")
    message(FATAL_ERROR "Expected Linux and the static SM120 proof build")
  endif()
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  set(base "${CMAKE_SOURCE_DIR}/native/host/neuro_miner.cpp")
  set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${base}")
  file(SHA256 "${base}" worker_sha)
  file(SHA256 "${src}/../bcexit7/exit_barrier.hpp" barrier_sha)
  if(NOT worker_sha STREQUAL "8dbb262783bfec07b88c9a39873b3fe7c0f65eb51df59f9ddb9ef69f67edafdf"
     OR NOT barrier_sha STREQUAL "32596d29d0c605d5821c46ac6514bc5068f76d73c2909c8149f5da34f2f4e056")
    message(FATAL_ERROR "Review the measured worker and shutdown path")
  endif()
  file(READ "${base}" unit)
  string(REPLACE "    if (config_path.empty()) {"
    "    if (config_path.empty()) fail(\"explicit test profile required\");\n    if (config_path.empty()) {"
    unit "${unit}")
  string(REPLACE "    std::string device_label = use_cuda"
    [=[    if (!use_cuda || !pipe || !progress || !drain_events || drain_generation.empty() ||
        release_context || batch || timing || config.device != 0 || config.tls ||
        config.rows != 1536 || config.cols != 5120 || config.pool_host != "127.0.0.1" ||
        config.worker != "loopback" || config.wallet.rfind("fixture-", 0) != 0 ||
        stop_path.empty() || max_seconds < 1 || max_seconds > 40 || max_attempts)
        fail("expected controlled local compact fixture");
    const int exit_channel = live19::arm();
    open_gate();
    std::string device_label = use_cuda]=] unit "${unit}")
  string(REPLACE "    worker.join();\n    if (timing"
    [=[    worker.join();
    if (!stats.fatal.load())
        bc_exit::retire(exit_channel, neuro::host::reclaim_idle_cuda_context);
    if (timing]=] unit "${unit}")
  if(NOT unit MATCHES "live19::arm" OR NOT unit MATCHES "bc_exit::retire")
    message(FATAL_ERROR "missing lifetime guards")
  endif()
  set(copy "${CMAKE_CURRENT_BINARY_DIR}/live19_miner.cpp")
  file(WRITE "${copy}" "#include \"lifetime.hpp\"\n${unit}")
  add_executable(live19_miner EXCLUDE_FROM_ALL "${copy}")
  target_include_directories(live19_miner PRIVATE "${src}" "${CMAKE_SOURCE_DIR}/native/host")
  target_compile_definitions(live19_miner PRIVATE NEURO_MINER_CUDA=1)
  target_link_libraries(live19_miner PRIVATE neuro_miner_console neuro_mining_cuda)
endfunction()
cmake_language(DEFER CALL live19_worker)
