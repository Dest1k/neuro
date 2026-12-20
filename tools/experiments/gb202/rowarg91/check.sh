#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# CUDA 13 host-only checks. No CUDA runtime or driver in either executable.
set -euo pipefail
export CUDA_VISIBLE_DEVICES=
src=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$src/../../../.." && pwd)
nv=${CUDA_HOME:-/usr/local/cuda}
cxx=${CXX:-g++}
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
for file in cuda/noise_fuse.cu cuda/noise_fuse.cuh cuda/mining_cuda.cu include/neuro/mining_cuda.hpp host/neuro_miner.cpp; do
    mkdir -p "native/$(dirname "$file")"
    cp "$root/native/$file" "native/$file"
done
includes=(-Inative/cuda -Inative/include -I"$root/native/include" -I"$root/native/cuda")
build_noise() {
    local tag=$1
    shift
    "$nv/bin/nvcc" -ccbin="$cxx" -std=c++17 -O3 -DNDEBUG -arch=sm_120 -Xptxas=-v \
        "${includes[@]}" "$@" -c native/cuda/noise_fuse.cu -o "$tag.o" 2>"$tag.log" ||
        { cat "$tag.log" >&2; return 1; }
    "$nv/bin/cuobjdump" -xelf all "$tag.o"
    objcopy --dump-section ".text=$tag.text" "$tag.o" unused.o
}
build_noise stock
patch --batch --forward --fuzz=0 -s -p1 <"$src/rowarg91.patch"
build_noise absent
build_noise off -DNEURO_ROWARG91=0
build_noise on -DNEURO_ROWARG91=1
for tag in absent off; do
    cmp stock.text "$tag.text"
    cmp stock.1.sm_120.cubin "$tag.1.sm_120.cubin"
done
python3 -IB "$src/kernels.py"
"$nv/bin/cuobjdump" -res-usage on.o | grep -A1 -E 'Function .*fuse_uniform_(row_kernel|kernelILb1)'
sed -n '/^    if (index < signal_row_words) {$/,/^    }$/p' native/cuda/noise_fuse.cu >store.inc
flags=(-std=c++17 -Wall -Wextra -Werror -O2 -DNEURO_ROWARG91=1 "${includes[@]}" -I"$nv/include")
"$cxx" "${flags[@]}" -I. "$src/dispatch.cpp" on.o -o dispatch
timeout 15s ./dispatch
# Allow the second geometry in this translation unit to exercise its fallback.
"$cxx" "${flags[@]}" -DNEURO_GB202GEO1=1 -ffunction-sections -fdata-sections \
    "$src/route.cpp" -Wl,--gc-sections -o route
timeout 15s ./route
