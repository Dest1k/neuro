#!/bin/sh
# Linux, SM120 toolchain. Only the host side runs. CUDA calls are simulated.
set -eu
cd "$(dirname "$0")/../../../.."
p=tools/experiments/gb202/rowpend48
case "${1:-rowpend48}" in
    rowpend48) test_src="$p/check.cpp"; b=build/rowpend48 ;;
    rowowner49) test_src="$p/../rowowner49/check.cpp"; b=build/rowowner49 ;;
    rowtrim50) test_src="$p/../rowowner49/check.cpp"; b=build/rowtrim50 ;;
    *) exit 2 ;;
esac
nv=${CUDA_HOME:-/usr/local/cuda}
cxx=${CXX:-c++}
export CUDA_VISIBLE_DEVICES=""
cmake -S . -B "$b" -DCMAKE_BUILD_TYPE=Release -DNEURO_ENABLE_CUDA=OFF -DNEURO_ENABLE_PROOF=OFF
cmake --build "$b" --target neuro_pearl_donor neuro_blake3 --parallel 4
patch --batch --fuzz=0 -o "$b/pearl_input.cpp" native/pearl/pearl_input.cpp <"$p/../rowuse47/use.patch"
if [ "$b" = build/rowtrim50 ]; then
    patch --batch --fuzz=0 -o "$b/row.inc" "$p/../rowprep35/row.inc" <"$p/../rowtrim50/trim.patch"
    patch --batch --fuzz=0 "$b/pearl_input.cpp" <"$p/../rowtrim50/reset.patch"
fi
patch --batch --fuzz=0 -o "$b/mining_cuda.cu" native/cuda/mining_cuda.cu <"$p/pending.patch"
set -- -std=c++17 -DNEURO_PININDEX44=1 -DNEURO_ROWPEND48=1 -DBLAKE3_USE_NEON=0 \
    -I native/include -I native/cuda
"$nv/bin/nvcc" -ccbin "${CUDAHOSTCXX:-$cxx}" "$@" -O3 -DNDEBUG -arch=sm_120 \
    --pre-include "$p/pending.hpp" -c "$b/mining_cuda.cu" -o "$b/mining_cuda.o"
for name in SetDevice GetDeviceProperties StreamCreateWithFlags Malloc Free MallocHost FreeHost \
            MemsetAsync MemcpyAsync StreamSynchronize Memcpy2DAsync EventCreate EventRecord \
            EventDestroy EventElapsedTime; do
    set -- "$@" "-Wl,--wrap=cuda$name"
done
if [ "$b" != build/rowpend48 ]; then
    set -- "$@" -Wl,--wrap=pearl_fill_random_a_row
fi
"$cxx" "$@" -O2 -Wall -Wextra -Werror -DNEURO_ROWUSE47=1 -I"$b" -I"$nv/include" \
    -I upstream/cppminer/include -I upstream/blake3/c -I "$p/../rowprep35" \
    "$test_src" "$b/mining_cuda.o" -L"$b" -lneuro_pearl_donor -lneuro_blake3 \
    native/host/compute_suspend.cpp -L"$nv/lib64" -lcudart_static -Wl,--gc-sections -lrt -pthread -ldl -o "$b/rowpend"
timeout 20s "$b/rowpend"
