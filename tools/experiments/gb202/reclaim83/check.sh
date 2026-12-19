#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Reproduce the rejected variant against a private copy. No CUDA runtime or GPU.
set -euo pipefail
: "${CUDA_INCLUDE:?set CUDA_INCLUDE to the CUDA headers directory}"
d=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$d/../../../.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
cp "$root/native/cuda/mining_cuda.cu" "$d/faults.cpp" .
echo "5dbd83b110810eef897507e16aeb8411481d46aec40a5288122e504be3d71a8b  mining_cuda.cu" | sha256sum -c -
patch -p1 --fuzz=0 <"$d/rejected.diff"
echo "925c4546bedced4fc9ecafd504f98989d9591e3fc8aae970a6e2d8c933dd74a7  mining_cuda.cu" | sha256sum -c -
for mode in 0 1; do
    "${CXX:-c++}" -std=c++17 -O2 -ffunction-sections -fdata-sections -Wl,--gc-sections \
        -DNEURO_RECLAIM83="$mode" -I"$root/native/include" -I"$root/native/cuda" \
        -I"$root/native" -I"$CUDA_INCLUDE" faults.cpp "$root/native/host/compute_suspend.cpp" \
        -pthread -o exercise
    for scenario in normal allocation reset properties switch suspend; do
        timeout 8s ./exercise "$scenario"
    done
done
