# Opt-in extension of ROLLCOST14. Use separate build directories with/without engine.patch.
include("${CMAKE_CURRENT_LIST_DIR}/../rollcost14/probe.cmake")
function(claimwait39_probe)
  if(NEURO_BTENGINE57 OR NEURO_PIPE_WAKE OR NEURO_PIPE_RECHECK OR NEURO_COMPACT_WITNESS)
    message(FATAL_ERROR "CLAIMWAIT39 requires the stock CPU worker settings")
  endif()
  set(src "${CMAKE_CURRENT_FUNCTION_LIST_DIR}")
  set(probe "${CMAKE_CURRENT_BINARY_DIR}/claimwait39.cpp")
  add_custom_command(OUTPUT "${probe}"
    COMMAND patch --batch --forward --fuzz=0 -s -o "${probe}" "${src}/../rollcost14/probe.cpp" "${src}/probe.patch"
    DEPENDS "${src}/../rollcost14/probe.cpp" "${src}/probe.patch" VERBATIM)
  add_executable(claimwait39 EXCLUDE_FROM_ALL "${probe}")
  add_dependencies(claimwait39 gap_engine)
  target_compile_definitions(claimwait39 PRIVATE WITH_WORKER=1)
  target_include_directories(claimwait39 PRIVATE native/host "${CMAKE_CURRENT_BINARY_DIR}/gapengine")
  target_link_libraries(claimwait39 PRIVATE neuro_miner_engine)
  target_link_options(claimwait39 PRIVATE "$<TARGET_PROPERTY:rollcost14_probe,LINK_OPTIONS>"
    "LINKER:--wrap=_ZN5neuro4host11MinerLedger5claimERKNS0_3JobEbb")
endfunction()
cmake_language(DEFER CALL claimwait39_probe)
