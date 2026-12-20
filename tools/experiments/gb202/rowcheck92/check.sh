#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# CUDA 13 compile/link only. The host test uses no driver or runtime.
set -euo pipefail
export CUDA_VISIBLE_DEVICES=
src=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$src/../../../.." && pwd)
nv=${CUDA_HOME:-/usr/local/cuda}
cxx=${CXX:-g++}
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
"$cxx" -std=c++17 -O2 -Wall -Wextra -Werror "$src/oracle_check.cpp" -o oracle_check
timeout 10s ./oracle_check
for file in cuda/noise_fuse.cu cuda/noise_fuse.cuh cuda/mining_cuda.cu include/neuro/mining_cuda.hpp host/neuro_miner.cpp; do
    mkdir -p "native/$(dirname "$file")"
    cp "$root/native/$file" "native/$file"
done
patch --batch --forward --fuzz=0 -s -p1 <"$src/../rowarg91/rowarg91.patch"
includes=(-Inative/cuda -Inative/include -I"$root/native/include" -I"$root/native/cuda")
flags=(-std=c++17 -O2 -Wall -Wextra -Werror -fPIC -I"$nv/include" "${includes[@]}")
for disabled in absent 0; do
    macro=()
    if [[ $disabled == 0 ]]; then macro=(-DNEURO_ROWARG91=0); fi
    if "$cxx" "${flags[@]}" "${macro[@]}" -c "$src/rowcheck92.cpp" -o invalid.o 2>invalid.log; then
        echo "unexpected compilation with setting $disabled" >&2
        exit 1
    fi
    grep -q 'error: #error .*requires NEURO_ROWARG91=1' invalid.log || { cat invalid.log >&2; exit 1; }
done
flags+=(-DNEURO_ROWARG91=1)
"$cxx" "${flags[@]}" -c "$src/rowcheck92.cpp" -o rowcheck.o
"$nv/bin/nvcc" -ccbin="$cxx" -std=c++17 -O3 -DNDEBUG -arch=sm_120 -Xcompiler=-fPIC \
    "${includes[@]}" -DNEURO_ROWARG91=1 -c native/cuda/noise_fuse.cu -o fuse.o
"$cxx" -shared -Wl,--no-undefined rowcheck.o fuse.o -L"$nv/lib64" -lcudart -o rowcheck.so
nm -DC --defined-only rowcheck.so | grep -F ' T check_rowarg92('
echo "SM120 link OK, GPU not run"
"$cxx" "${flags[@]}" "$src/host_check.cpp" rowcheck.o -o host_check
timeout 30s ./host_check
