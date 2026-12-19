#!/bin/sh
# Linux, CUDA 13, static runtime and GNU ld. Use the CLEARINDEX60=ON build.
set -eu
build=$(realpath "${1:?pass the CMake build directory}")
cd "$(dirname "$0")"
grep -qx 'NEURO_CLEARINDEX60:BOOL=ON' "$build/CMakeCache.txt"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
nv=${CUDA_HOME:-/usr/local/cuda}
set --
for fn in __cudaPushCallConfiguration __cudaPopCallConfiguration __cudaGetKernel \
          __cudaLaunchKernel cudaGetLastError; do
    set -- "$@" "-Wl,--wrap=$fn"
done
"${CXX:-c++}" -std=c++17 -O2 -Wall -Wextra -Werror -DNEURO_CLEARINDEX60=1 \
    -I../../../../native/cuda -I"$nv/include" dispatch.cpp "$@" -L"$build" \
    -lneuro_noise_cuda -L"$nv/lib64" -lcudart_static -lrt -pthread -ldl -o "$tmp/dispatch"
CUDA_VISIBLE_DEVICES="" "$tmp/dispatch"
