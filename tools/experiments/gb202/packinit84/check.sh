#!/bin/sh
# Linux, CPU only. Use the existing neuro_pearl_input CMake build.
set -eu
build=$(realpath "${1:?pass the build directory}")
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
src=../../../../native
base="$src/cuda/mining_cuda.cu"
echo "5dbd83b110810eef897507e16aeb8411481d46aec40a5288122e504be3d71a8b  $base" | sha256sum --status -c -
patch -s --batch --forward --fuzz=0 -o "$tmp/mining_cuda.cu" "$base" <packinit84.patch
echo "d210dcd81b05cd8775430b2048e7bbddb295e68769f13bd3b621aeee435fbcd8  $tmp/mining_cuda.cu" | sha256sum --status -c -
sed -n '/^struct Uploads {/,/^void enqueue_panel(/{ /^void enqueue_panel(/!p; }' \
    "$tmp/mining_cuda.cu" >"$tmp/upload.inc"
"${CXX:-c++}" -std=c++17 -O3 -Wall -Wextra -Werror -I"$tmp" -I"$src/include" \
    -I"$src/cuda" -I"${CUDA_HOME:-/usr/local/cuda}/include" pair.cpp \
    "$build/libneuro_pearl_input.a" "$build/libneuro_pearl_donor.a" \
    "$build/libneuro_blake3.a" -pthread -o "$tmp/pair"
unset MALLOC_TRIM_THRESHOLD_ MALLOC_MMAP_THRESHOLD_
echo 'allocator,input,pair,order,original_ns,candidate_ns'
"$tmp/pair" default
MALLOC_TRIM_THRESHOLD_=134217728 MALLOC_MMAP_THRESHOLD_=33554432 "$tmp/pair" retained
MALLOC_MMAP_THRESHOLD_=131072 "$tmp/pair" mmap
