#!/bin/sh
# Linux CPU-only, real donor and proof libraries. Isolated adapter, coordinator and engine.
set -eu
cd "$(dirname "$0")/../../../.."
p=tools/experiments/gb202/rowengine52
b=build/rowengine52
cxx=${CXX:-c++}
export CUDA_VISIBLE_DEVICES=""
lib=${NEURO_PROOF_LIBRARY:-"$PWD/build/proof-target/x86_64-unknown-linux-gnu/release/libcp_proof_ffi.a"}
report=${NEURO_PROOF_BUILD_REPORT:-"$PWD/artifacts/proof-build.json"}
cmake -S . -B "$b" -DCMAKE_BUILD_TYPE=Release -DNEURO_ENABLE_CUDA=OFF -DNEURO_ENABLE_PROOF=ON \
    -DNEURO_PROOF_LIBRARY="$lib" -DNEURO_PROOF_BUILD_REPORT="$report"
cmake --build "$b" --target neuro_miner_ledger neuro_pool_session --parallel 4
mkdir -p "$b/neuro"
patch --batch --fuzz=0 -o "$b/pearl_input.cpp" native/pearl/pearl_input.cpp <"$p/../rowuse47/use.patch"
patch --batch --fuzz=0 -o "$b/neuro/mining_job.hpp" native/include/neuro/mining_job.hpp <"$p/../rowclaim51/header.patch"
patch --batch --fuzz=0 -o "$b/mining_job.cpp" native/host/mining_job.cpp <"$p/../rowclaim51/claim.patch"
compile_engine() {
    "$cxx" -std=c++17 -O2 -Wall -Wextra -Werror -Wno-missing-field-initializers -DNEURO_ROWUSE47=1 -DBLAKE3_USE_NEON=0 \
        -I "$b" -I "$p/../rowclaim51" -I native/tests -I "$p/../rowprep35" -I native/host -I native/include \
        -I native -I upstream/cppminer/include -I upstream/blake3/c "$@"
}
compile_engine -c "$b/pearl_input.cpp" -o "$b/input.o"
compile_engine -c "$b/mining_job.cpp" -o "$b/job.o"
patch --batch --fuzz=0 -o "$b/neuro/miner_engine.hpp" native/include/neuro/miner_engine.hpp <"$p/header.patch"
patch --batch --fuzz=0 -o "$b/miner_engine.cpp" native/host/miner_engine.cpp <"$p/engine.patch"
patch --batch --fuzz=0 -o "$b/neuro/inference_gate.hpp" native/include/neuro/inference_gate.hpp <"$p/control-header.patch"
patch --batch --fuzz=0 -o "$b/inference_gate.cpp" native/host/inference_gate.cpp <"$p/control.patch"
compile_engine -c "$b/miner_engine.cpp" -o "$b/engine.o"
compile_engine -Wno-error=sign-compare -c "$b/inference_gate.cpp" -o "$b/gate.o"
set -- "$b/engine.o" "$b/gate.o" -L"$b" -lneuro_miner_ledger -lneuro_pool_session -lneuro_pool_wire \
    -lneuro_search_journal "$b/job.o" -lneuro_pearl_proof "$b/input.o" -lneuro_pearl_donor \
    -lneuro_fullk_reference "$lib" -lneuro_compute_suspend -lneuro_blake3 -Wl,--gc-sections -lutil -lrt -pthread -lm -ldl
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
