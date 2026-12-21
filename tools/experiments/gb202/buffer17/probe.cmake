# SPDX-License-Identifier: MIT
# Opt-in only. Add no definitions to the production targets.
function(buffer17_probe)
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  if(NOT TARGET neuro_miner_ledger)
    message(FATAL_ERROR "Require NEURO_ENABLE_PROOF=ON")
  endif()
  foreach(item IN ITEMS
      "host/miner_ledger.cpp:aff5c118f9506fb9590ba3a805ed92afb013bf214a330d11f75ec471f4940c7c"
      "../tools/experiments/gb202/bcexit7/exit_barrier.hpp:32596d29d0c605d5821c46ac6514bc5068f76d73c2909c8149f5da34f2f4e056"
      "cuda/mining_cuda.cu:5dbd83b110810eef897507e16aeb8411481d46aec40a5288122e504be3d71a8b"
      "host/mining_job.cpp:ea20f3908e0d3627acdb584264c5571651980bcde5727208ec43ccd89f08d476"
      "host/compute_suspend.cpp:5bd746a02bedc26b4631e3b9e31a16d2bcec6e7dd24125ad363585368fe9576f")
    string(REPLACE ":" ";" pair "${item}")
    list(GET pair 0 name)
    list(GET pair 1 wanted)
    file(SHA256 "${CMAKE_SOURCE_DIR}/native/${name}" actual)
    if(NOT actual STREQUAL wanted)
      message(FATAL_ERROR "Recheck the yield boundary in ${name}")
    endif()
  endforeach()
  if(NEURO_ENABLE_CUDA)
    if(NOT CMAKE_CUDA_ARCHITECTURES STREQUAL "120-real" OR NOT CMAKE_CUDA_RUNTIME_LIBRARY STREQUAL "Static")
      message(FATAL_ERROR "Use the native SM120 static CUDA profile")
    endif()
    # device.cu includes the real scanner once for access to its private stream.
    add_executable(buffer17 EXCLUDE_FROM_ALL "${src}/runner.cpp" "${src}/device.cu" native/cuda/jackpot.cu)
    target_include_directories(buffer17 PRIVATE native/cuda)
    target_link_libraries(buffer17 PRIVATE neuro_miner_ledger neuro_fullk_cuda neuro_noise_cuda)
    set_target_properties(buffer17 PROPERTIES CUDA_STANDARD 17 CUDA_STANDARD_REQUIRED YES)
  else()
    add_executable(buffer17_host EXCLUDE_FROM_ALL "${src}/runner.cpp" "${src}/model.cpp")
    target_compile_definitions(buffer17_host PRIVATE BUFFER17_HOST=1)
    target_link_libraries(buffer17_host PRIVATE neuro_miner_ledger)
    add_executable(buffer17_ledger EXCLUDE_FROM_ALL "${src}/../yield16/ledger_test.cpp")
    target_link_libraries(buffer17_ledger PRIVATE neuro_miner_ledger)
  endif()
endfunction()
cmake_language(DEFER CALL buffer17_probe)
