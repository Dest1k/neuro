# Official BLAKE3 1.8.5, pinned independently in upstream/sources.lock.json.
# x86 builds the C intrinsics. Dispatch checks CPUID and falls back to portable.
# No assembly and no TBB. The portable sources stay in the library either way.
include_guard(GLOBAL)

set(NEURO_BLAKE3_C_DIR "${CMAKE_CURRENT_LIST_DIR}/../upstream/blake3/c")
foreach(source IN ITEMS blake3.c blake3_dispatch.c blake3_portable.c blake3.h blake3_impl.h
                        blake3_sse2.c blake3_sse41.c blake3_avx2.c blake3_avx512.c)
  if(NOT EXISTS "${NEURO_BLAKE3_C_DIR}/${source}")
    message(FATAL_ERROR "Initialize pinned BLAKE3: git submodule update --init --recursive")
  endif()
endforeach()

add_library(neuro_blake3 STATIC
  "${NEURO_BLAKE3_C_DIR}/blake3.c"
  "${NEURO_BLAKE3_C_DIR}/blake3_dispatch.c"
  "${NEURO_BLAKE3_C_DIR}/blake3_portable.c")
target_include_directories(neuro_blake3 PUBLIC "${NEURO_BLAKE3_C_DIR}")
target_compile_definitions(neuro_blake3 PUBLIC BLAKE3_USE_NEON=0)

if(CMAKE_SYSTEM_PROCESSOR MATCHES "AMD64|amd64|x86_64|i[3-6]86|X86")
  target_sources(neuro_blake3 PRIVATE
    "${NEURO_BLAKE3_C_DIR}/blake3_sse2.c"
    "${NEURO_BLAKE3_C_DIR}/blake3_sse41.c"
    "${NEURO_BLAKE3_C_DIR}/blake3_avx2.c"
    "${NEURO_BLAKE3_C_DIR}/blake3_avx512.c")
  if(MSVC)
    if(CMAKE_SIZEOF_VOID_P EQUAL 4)
      set_source_files_properties("${NEURO_BLAKE3_C_DIR}/blake3_sse2.c"
        PROPERTIES COMPILE_OPTIONS "/arch:SSE2")
    endif()
    # MSVC has no SSE4.1 switch. Upstream compiles that file as AVX.
    set_source_files_properties("${NEURO_BLAKE3_C_DIR}/blake3_sse41.c"
      PROPERTIES COMPILE_OPTIONS "/arch:AVX")
    set_source_files_properties("${NEURO_BLAKE3_C_DIR}/blake3_avx2.c"
      PROPERTIES COMPILE_OPTIONS "/arch:AVX2")
    set_source_files_properties("${NEURO_BLAKE3_C_DIR}/blake3_avx512.c"
      PROPERTIES COMPILE_OPTIONS "/arch:AVX512")
  else()
    set_source_files_properties("${NEURO_BLAKE3_C_DIR}/blake3_sse2.c"
      PROPERTIES COMPILE_OPTIONS "-msse2")
    set_source_files_properties("${NEURO_BLAKE3_C_DIR}/blake3_sse41.c"
      PROPERTIES COMPILE_OPTIONS "-msse4.1")
    set_source_files_properties("${NEURO_BLAKE3_C_DIR}/blake3_avx2.c"
      PROPERTIES COMPILE_OPTIONS "-mavx2")
    set_source_files_properties("${NEURO_BLAKE3_C_DIR}/blake3_avx512.c"
      PROPERTIES COMPILE_OPTIONS "-mavx512f;-mavx512vl")
  endif()
else()
  target_compile_definitions(neuro_blake3 PUBLIC
    BLAKE3_NO_SSE2 BLAKE3_NO_SSE41 BLAKE3_NO_AVX2 BLAKE3_NO_AVX512)
endif()

set_target_properties(neuro_blake3 PROPERTIES
  C_STANDARD 11 C_STANDARD_REQUIRED ON C_EXTENSIONS OFF)
