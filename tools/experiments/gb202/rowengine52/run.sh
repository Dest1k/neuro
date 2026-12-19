#!/bin/sh
# Linux CPU-only, real donor and proof libraries. Isolated adapter, coordinator and engine.
set -eu
cd "$(dirname "$0")/../../../.."
p=tools/experiments/gb202/rowengine52
b=build/rowengine52
. "$p/build.sh"
compile_engine "$p/check.cpp" "$@" -Wl,--wrap=pearl_fill_random_a_row -o "$b/check"
timeout 30s "$b/check"
# Exercise the alternate post-miss polling path with the same instrumented test.
compile_engine -Wno-error=sign-compare -DNEURO_PIPE_RECHECK=1 -c "$b/inference_gate.cpp" -o "$b/recheck.o"
shift 2
compile_engine "$p/check.cpp" "$b/engine.o" "$b/recheck.o" "$@" -Wl,--wrap=pearl_fill_random_a_row -o "$b/recheck"
timeout 30s "$b/recheck"
set -- "$b/engine.o" "$b/gate.o" "$@"
compile_engine native/tests/miner_engine_test.cpp "$@" -o "$b/regression"
timeout 180s "$b/regression"
