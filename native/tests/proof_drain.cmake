# Obtain the actual mangled names from the calling objects, after they have
# been built. Refuse an ABI change that makes a wrap silent or ambiguous.
function(resolve_call archive prefix output)
  execute_process(COMMAND "${NM}" -u "${archive}"
                  OUTPUT_VARIABLE unresolved COMMAND_ERROR_IS_FATAL ANY)
  string(REGEX MATCHALL "${prefix}[A-Za-z0-9_]+" matches "${unresolved}")
  list(LENGTH matches count)
  if(NOT count EQUAL 1)
    message(FATAL_ERROR "expected exactly one call to ${prefix} in ${archive}")
  endif()
  set(${output} "${matches}" PARENT_SCOPE)
endfunction()

resolve_call("${ENGINE}" "_ZN5neuro4host11Coordinator11run_attempt" attempt)
resolve_call("${JOB}" "_ZN5neuro5proof12verify_plain" verify)
file(WRITE "proof_drain_symbols.hpp"
     "#define NEURO_TEST_RUN_ATTEMPT \"${attempt}\"\n#define NEURO_TEST_VERIFY \"${verify}\"\n")
file(WRITE "proof_drain_link.rsp" "--wrap=${attempt}\n--wrap=${verify}\n")
