#!/bin/sh
# Linux, C++17 and CUDA headers only. No driver or device calls.
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
src=../../../../native/cuda
patch -s --batch --forward --fuzz=0 -o "$tmp/blocked.cu" "$src/mining_cuda.cu" <rows.patch
sed -n '/^struct Uploads {/,/^};/p' "$src/mining_cuda.cu" >"$tmp/uploads.inc"
sed -n '/^void pack_compact_bt(/,/^}/p' "$src/mining_cuda.cu" >"$tmp/original.inc"
sed -n '/^void pack_compact_bt(/,/^}/p' "$tmp/blocked.cu" >"$tmp/blocked.inc"
"${CXX:-c++}" -std=c++17 -O3 -Wall -Wextra -Werror -I"$tmp" -I"$src" \
    -I"${CUDA_HOME:-/usr/local/cuda}/include" pair.cpp -o "$tmp/pair"
case "${1:-normal}" in
    normal) "$tmp/pair" ;;
    retain) MALLOC_TRIM_THRESHOLD_=134217728 MALLOC_MMAP_THRESHOLD_=33554432 "$tmp/pair" ;;
    *) exit 2 ;;
esac
