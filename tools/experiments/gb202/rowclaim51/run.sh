#!/bin/sh
# Linux CPU-only, real donor and proof libraries. Isolated adapter and coordinator.
set -eu
cd "$(dirname "$0")/../../../.."
p=tools/experiments/gb202/rowclaim51
b=build/rowclaim51
cxx=${CXX:-c++}
case "${1:-cpu}" in
    cpu|pinned) mode=${1:-cpu} ;;
    *) exit 2 ;;
esac
export CUDA_VISIBLE_DEVICES=""
lib=${NEURO_PROOF_LIBRARY:-"$PWD/build/proof-target/x86_64-unknown-linux-gnu/release/libcp_proof_ffi.a"}
report=${NEURO_PROOF_BUILD_REPORT:-"$PWD/artifacts/proof-build.json"}
cmake -S . -B "$b" -DCMAKE_BUILD_TYPE=Release -DNEURO_ENABLE_CUDA=OFF -DNEURO_ENABLE_PROOF=ON \
    -DNEURO_PROOF_LIBRARY="$lib" -DNEURO_PROOF_BUILD_REPORT="$report"
cmake --build "$b" --target neuro_pearl_proof neuro_compute_suspend --parallel 4
mkdir -p "$b/neuro"
patch --batch --fuzz=0 -o "$b/pearl_input.cpp" native/pearl/pearl_input.cpp <"$p/../rowuse47/use.patch"
patch --batch --fuzz=0 -o "$b/neuro/mining_job.hpp" native/include/neuro/mining_job.hpp <"$p/header.patch"
patch --batch --fuzz=0 -o "$b/mining_job.cpp" native/host/mining_job.cpp <"$p/claim.patch"
compile_claim() {
    "$cxx" -std=c++17 -O2 -Wall -Wextra -Werror -Wno-missing-field-initializers -DNEURO_ROWUSE47=1 -DBLAKE3_USE_NEON=0 \
        -I "$b" -I "$p" -I "$p/../rowprep35" -I native/host -I native/include \
        -I native -I upstream/cppminer/include -I upstream/blake3/c "$@"
}
compile_claim -c "$b/pearl_input.cpp" -o "$b/input.o"
compile_claim -c "$b/mining_job.cpp" -o "$b/job.o"
set -- "$b/job.o" -L"$b" -lneuro_pearl_proof "$b/input.o" -lneuro_pearl_donor -lneuro_blake3 \
    -lneuro_fullk_reference "$lib" -lneuro_compute_suspend -Wl,--gc-sections -lutil -lrt -pthread -lm -ldl
compile_claim native/tests/mining_job_test.cpp "$@" -o "$b/regression"
timeout 90s "$b/regression"
if [ "$mode" = pinned ]; then
    nv=${CUDA_HOME:-/usr/local/cuda}
    pend="$p/../rowpend48"
    patch --batch --fuzz=0 -o "$b/mining_cuda.cu" native/cuda/mining_cuda.cu <"$pend/pending.patch"
    set -- -DNEURO_PININDEX44=1 -DNEURO_ROWPEND48=1 -I native/cuda -I"$nv/include" "$b/mining_cuda.o" "$@" -L"$nv/lib64" -lcudart_static
    "$nv/bin/nvcc" -ccbin "${CUDAHOSTCXX:-$cxx}" -std=c++17 -O3 -DNDEBUG -arch=sm_120 \
        -DNEURO_PININDEX44=1 -DNEURO_ROWPEND48=1 -I "$b" -I native/include -I native/cuda \
        --pre-include "$pend/pending.hpp" -c "$b/mining_cuda.cu" -o "$b/mining_cuda.o"
    for name in SetDevice GetDeviceProperties StreamCreateWithFlags Malloc Free MallocHost FreeHost \
                MemsetAsync MemcpyAsync StreamSynchronize Memcpy2DAsync EventCreate EventRecord \
                EventDestroy EventElapsedTime; do
        set -- "$@" "-Wl,--wrap=cuda$name"
    done
fi
compile_claim "$p/check.cpp" "$@" -Wl,--wrap=pearl_fill_random_a_row -o "$b/check"
timeout 30s "$b/check"
