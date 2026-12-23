# SPDX-License-Identifier: MIT
# Opt-in only. Add no definitions to the production targets.
function(burst137_probe)
  if(NEURO_CUT138)
    set(probe cut138)
  else()
    set(probe burst137)
  endif()
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../${probe}")
  if(NOT TARGET neuro_miner_ledger)
    message(FATAL_ERROR "Require NEURO_ENABLE_PROOF=ON")
  endif()
  foreach(item IN ITEMS
      "host/miner_ledger.cpp:814494a42b9d7535eb3aee3c9b760419b8c8bce2b8dfd2187e7ee4010f8aa7bf"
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

  set(reference "${src}/../buffer17")
  set(unit "${CMAKE_CURRENT_BINARY_DIR}/${probe}_runner.cpp")
  set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
      "${reference}/runner.cpp" "${src}/runner.patch")
  file(SHA256 "${reference}/runner.cpp" reference_sha)
  if(NOT reference_sha STREQUAL "da1e5b5c9ba9553c9149033e4f77162202706b45af457807fa96c84b8f802fd4")
    message(FATAL_ERROR "Review the original BUFFER17 measurement before adapting it")
  endif()
  find_program(BURST137_PATCH patch REQUIRED)
  execute_process(COMMAND "${BURST137_PATCH}" --batch --fuzz=0 --forward
                          -o "${unit}" "${reference}/runner.cpp" -i "${src}/runner.patch"
                  COMMAND_ERROR_IS_FATAL ANY)
  if(NEURO_ENABLE_CUDA)
    if(NOT CMAKE_CUDA_ARCHITECTURES STREQUAL "120-real" OR NOT CMAKE_CUDA_RUNTIME_LIBRARY STREQUAL "Static")
      message(FATAL_ERROR "Use the native SM120 static CUDA profile")
    endif()
    set(target ${probe})
    add_executable(${target} EXCLUDE_FROM_ALL "${unit}" "${reference}/device.cu" native/cuda/jackpot.cu)
    target_include_directories(${target} PRIVATE native/cuda)
    target_link_libraries(${target} PRIVATE neuro_fullk_cuda neuro_noise_cuda)
    set_target_properties(${target} PROPERTIES CUDA_STANDARD 17 CUDA_STANDARD_REQUIRED YES)
  else()
    set(target ${probe}_host)
    add_executable(${target} EXCLUDE_FROM_ALL "${unit}" "${reference}/model.cpp")
    target_compile_definitions(${target} PRIVATE BUFFER17_HOST=1)
  endif()
  target_include_directories(${target} PRIVATE "${src}" "${reference}")
  target_link_libraries(${target} PRIVATE neuro_miner_ledger)
endfunction()
cmake_language(DEFER CALL burst137_probe)
