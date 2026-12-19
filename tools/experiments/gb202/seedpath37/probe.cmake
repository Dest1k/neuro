# Opt-in CPU extension of ROLLCOST14.
include("${CMAKE_CURRENT_LIST_DIR}/../rollcost14/probe.cmake")
function(seedpath37_probes)
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  set(seed "${src}/../zeroseed55")
  set(gen "${CMAKE_CURRENT_BINARY_DIR}/seedpath37")
  set(adapter "${CMAKE_SOURCE_DIR}/native/pearl/pearl_input.cpp")
  set(outputs "${gen}/stock.cpp" "${gen}/seed.cpp" "${gen}/reset.inc" "${gen}/probe.cpp")
  add_custom_command(OUTPUT ${outputs}
    COMMAND "${Python3_EXECUTABLE}" -IBS "${src}/fixture.py" "${adapter}" "${gen}"
    DEPENDS "${src}/fixture.py" "${src}/probe.patch" "${src}/../rollcost14/probe.cpp"
            "${adapter}" "${seed}/adapter.patch" "${seed}/reset.inc" VERBATIM)
  add_custom_target(seedpath37_generate DEPENDS ${outputs})
  # Same donor translation unit (including the existing export) in both.
  add_library(seedpath37_export OBJECT EXCLUDE_FROM_ALL "${seed}/export.c")
  target_include_directories(seedpath37_export PRIVATE upstream/cppminer/src/common)
  target_link_libraries(seedpath37_export PRIVATE neuro_pearl_donor)
  target_compile_definitions(seedpath37_export PRIVATE NEURO_BOUNDED_HOST=1)
  target_compile_options(seedpath37_export PRIVATE -ffunction-sections -fdata-sections)
  foreach(mode IN ITEMS stock seed)
    set(t "seedpath37_${mode}")
    add_executable(${t} EXCLUDE_FROM_ALL "${gen}/probe.cpp" "${gen}/${mode}.cpp")
    add_dependencies(${t} gap_engine seedpath37_generate)
    target_compile_definitions(${t} PRIVATE WITH_WORKER=1)
    target_include_directories(${t} PRIVATE native/host "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
    target_link_libraries(${t} PRIVATE seedpath37_export neuro_miner_engine)
    target_link_options(${t} PRIVATE "$<TARGET_PROPERTY:rollcost14_probe,LINK_OPTIONS>")
  endforeach()
  # Separate follow-up to preserve the original pair and its binaries.
  add_custom_command(OUTPUT "${gen}/late.cpp"
    COMMAND patch --batch --fuzz=0 --forward -s -o "${gen}/late.cpp" "${gen}/probe.cpp" "${src}/late.patch"
    DEPENDS seedpath37_generate "${gen}/probe.cpp" "${src}/late.patch" VERBATIM)
  add_custom_target(seedpath37_late_generate DEPENDS "${gen}/late.cpp")
  foreach(mode IN ITEMS stock seed)
    set(t "seedpath37_late_${mode}")
    add_executable(${t} EXCLUDE_FROM_ALL "${gen}/late.cpp" "${gen}/${mode}.cpp")
    add_dependencies(${t} gap_engine seedpath37_generate seedpath37_late_generate)
    target_compile_definitions(${t} PRIVATE WITH_WORKER=1)
    target_include_directories(${t} PRIVATE native/host "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
    target_link_libraries(${t} PRIVATE seedpath37_export neuro_miner_engine)
    target_link_options(${t} PRIVATE "$<TARGET_PROPERTY:rollcost14_probe,LINK_OPTIONS>")
  endforeach()
endfunction()
cmake_language(DEFER CALL seedpath37_probes)
