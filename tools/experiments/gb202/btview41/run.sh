#!/bin/sh
# Linux CPU only. Use a configured local build of neuro_pearl_input.
set -eu
build=$(realpath "${1:?pass the CMake build directory}")
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
src=../../../../native
sed -n '/^struct Uploads {/,/^void enqueue_panel(/{ /^void enqueue_panel(/!p; }' \
    "$src/cuda/mining_cuda.cu" >"$tmp/upload.inc"
"${CXX:-c++}" -std=c++17 -O3 -Wall -Wextra -Werror -I"$tmp" -I"$src/include" \
    -I"$src/cuda" -I"${CUDA_HOME:-/usr/local/cuda}/include" pair.cpp \
    "$build/libneuro_pearl_input.a" "$build/libneuro_pearl_donor.a" \
    "$build/libneuro_blake3.a" -pthread -o "$tmp/pair"
shift
"$tmp/pair" "$@"
