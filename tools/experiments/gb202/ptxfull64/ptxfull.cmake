# SPDX-License-Identifier: MIT
# PTXFULL64. Include explicitly, for example:
#   -DCMAKE_PROJECT_neuro_INCLUDE=/absolute/path/ptxfull.cmake
#   -DNEURO_PTXFULL64_OPT=1        # or 3
#
# Append the selected ptxas optimization only to the production CUDA target
# neuro_fullk_cuda. Its sole translation unit is fullk_kernel.cu. The existing
# -Xptxas=-v and every other target and CUDA unit remain untouched.

set(NEURO_PTXFULL64_OPT "" CACHE STRING
    "PTXAS optimization for the production fullk_kernel.cu unit (1 or 3)")
if(NOT NEURO_PTXFULL64_OPT STREQUAL "1" AND
   NOT NEURO_PTXFULL64_OPT STREQUAL "3")
    message(FATAL_ERROR
        "PTXFULL64: set -DNEURO_PTXFULL64_OPT=1 or -DNEURO_PTXFULL64_OPT=3 explicitly")
endif()

function(neuro_ptxfull64_apply opt)
    if(NOT TARGET neuro_fullk_cuda)
        message(FATAL_ERROR "PTXFULL64: target neuro_fullk_cuda is missing")
    endif()
    get_target_property(kind neuro_fullk_cuda TYPE)
    if(NOT kind STREQUAL "STATIC_LIBRARY")
        message(FATAL_ERROR
            "PTXFULL64: neuro_fullk_cuda is '${kind}', expected STATIC_LIBRARY")
    endif()
    get_target_property(sources neuro_fullk_cuda SOURCES)
    if(NOT sources)
        message(FATAL_ERROR "PTXFULL64: neuro_fullk_cuda has no source list")
    endif()
    list(LENGTH sources source_count)
    if(NOT source_count EQUAL 1)
        message(FATAL_ERROR
            "PTXFULL64: neuro_fullk_cuda has ${source_count} sources, "
            "expected exactly one fullk_kernel.cu")
    endif()
    get_filename_component(source_abs "${sources}" ABSOLUTE BASE_DIR "${CMAKE_SOURCE_DIR}")
    set(expected_source "${CMAKE_SOURCE_DIR}/native/cuda/fullk_kernel.cu")
    get_filename_component(expected_source "${expected_source}" ABSOLUTE)
    if(NOT source_abs STREQUAL expected_source)
        message(FATAL_ERROR
            "PTXFULL64: neuro_fullk_cuda source is '${source_abs}', "
            "expected '${expected_source}'")
    endif()
    get_target_property(existing neuro_fullk_cuda COMPILE_OPTIONS)
    string(TOUPPER "${CMAKE_BUILD_TYPE}" config)
    set(flags "${CMAKE_CUDA_FLAGS} ${CMAKE_CUDA_FLAGS_${config}} ${existing}")
    if(flags MATCHES "(-Xptxas|--ptxas-options)[= ]+[^ ;]*(-O|--opt-level)")
        message(FATAL_ERROR "PTXFULL64: assembler optimization already specified")
    endif()
    target_compile_options(neuro_fullk_cuda PRIVATE "-Xptxas=-O${opt}")
endfunction()

cmake_language(DEFER CALL neuro_ptxfull64_apply "${NEURO_PTXFULL64_OPT}")
