#!/bin/sh
# Linux, GNU ld, NEURO_PININDEX44=ON and static CUDA runtime.
set -eu
build=$(realpath "${1:?pass the CMake build directory}")
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
src=../../../../native
nv=${CUDA_HOME:-/usr/local/cuda}
set --
for name in SetDevice GetDeviceProperties StreamCreateWithFlags Malloc Free MallocHost FreeHost \
            MemsetAsync MemcpyAsync StreamSynchronize Memcpy2DAsync; do
    set -- "$@" "-Wl,--wrap=cuda$name"
done
"${CXX:-c++}" -std=c++17 -O2 -Wall -Wextra -Werror -DNEURO_PININDEX44=1 \
    -I"$src/include" -I"$src/cuda" -I"$nv/include" readback.cpp "$@" -L"$build" \
    -lneuro_mining_cuda -lneuro_pearl_input -lneuro_pearl_donor -lneuro_blake3 \
    -lneuro_compute_suspend -L"$nv/lib64" -lcudart_static -lrt -pthread -ldl -o "$tmp/readback"
CUDA_VISIBLE_DEVICES="" "$tmp/readback"
