#!/bin/sh
# Linux CPU test. Reuse PACKINIT84's reference, adapter calls and ABBA schedule.
set -eu
build=$(realpath "${1:?pass the build directory}")
cd "$(dirname "$0")"
echo '875337fe4a6404ccd1dc3b709f60ca17436f75a06f64537f923f2adcbfbb17b7  ../packinit84/pair.cpp' | sha256sum --status -c -
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
src=../../../../native
base="$src/cuda/mining_cuda.cu"
echo "5dbd83b110810eef897507e16aeb8411481d46aec40a5288122e504be3d71a8b  $base" | sha256sum --status -c -
patch -s --batch --forward --fuzz=0 -o "$tmp/base.cu" "$base" < ../packinit84/packinit84.patch
echo "d210dcd81b05cd8775430b2048e7bbddb295e68769f13bd3b621aeee435fbcd8  $tmp/base.cu" | sha256sum --status -c -
patch -s --batch --forward --fuzz=0 -o "$tmp/tile.cu" "$tmp/base.cu" < packtile87.patch
echo "1096d8118dd8c3ff1d2a3052c04088abf6bfa5b9d2f3752e0e38e3bc02adff14  $tmp/tile.cu" | sha256sum --status -c -
for variant in base tile; do
    sed -n '/^struct Uploads {/,/^void enqueue_panel(/{ /^void enqueue_panel(/!p; }' \
        "$tmp/$variant.cu" >"$tmp/$variant.inc"
done

case "${2-base}" in
    base) ;; # PACKINIT84 as originally built
    off)  cp "$tmp/tile.inc" "$tmp/base.inc" ;; # same helper, 128 rows
    *) echo 'expected base or off' >&2; exit 2 ;;
esac
# The original harness uses the value of PACKINIT84 as its A/B selector.
# Keep PACKINIT84 on inside both includes and restore the selector on exit.
cat >"$tmp/upload.inc" <<'INC'
#if NEURO_PACKINIT84 == 0
#undef NEURO_PACKINIT84
#define NEURO_PACKINIT84 1
#define NEURO_PACKTILE87 0
#include "base.inc"
#undef NEURO_PACKTILE87
#undef NEURO_PACKINIT84
#define NEURO_PACKINIT84 0
#else
#define NEURO_PACKTILE87 1
#include "tile.inc"
#undef NEURO_PACKTILE87
#endif
INC
"${CXX:-c++}" -std=c++17 -O3 -Wall -Wextra -Werror -I"$tmp" -I"$src/include" \
    -I"$src/cuda" -I"${CUDA_HOME:-/usr/local/cuda}/include" ../packinit84/pair.cpp \
    "$build/libneuro_pearl_input.a" "$build/libneuro_pearl_donor.a" \
    "$build/libneuro_blake3.a" -pthread -o "$tmp/pair"
unset MALLOC_TRIM_THRESHOLD_ MALLOC_MMAP_THRESHOLD_
echo 'allocator,input,pair,order,original_ns,candidate_ns'
"$tmp/pair" default
MALLOC_TRIM_THRESHOLD_=134217728 MALLOC_MMAP_THRESHOLD_=33554432 "$tmp/pair" retained
MALLOC_MMAP_THRESHOLD_=131072 "$tmp/pair" mmap
