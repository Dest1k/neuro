#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# CUDA 13.0, Linux. Host stubs only. No driver, device access or execution.
set -euo pipefail
export CUDA_VISIBLE_DEVICES=""
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
compiler=${CXX:-g++}
nvcc=${NVCC:-nvcc}
cuda=${CUDA_HOME:-$(dirname "$(dirname "$(command -v "$nvcc")")")}
cd "$tmp"
mkdir -p native/cuda tools/experiments/gb202
cp "$root"/native/cuda/{fullk_kernel.cu,fullk_pipeline.cuh,fullk_lane.cuh} native/cuda/
patch --batch --fuzz=0 -p1 < "$here/stripe74.patch"
python3 -IB "$here/../check_stripes.py"
# Exercise the extracted fragment loop at both stripe widths.
for width in 2 4; do
    test_script=tools/experiments/gb202/check.sh
    sed "s/Stripe = 2;/Stripe = $width;/" "$here/../check_btfrag45.sh" >"$test_script"
    grep -q "Stripe = $width;" "$test_script"
    CXX="$compiler" sh "$test_script"
done
flags=(-ccbin "$compiler" -std=c++17 -arch=sm_120 -O3 -DNDEBUG -I "$root/native/include")
for mode in 0 1; do
    for feature in base STOREC42 GB202GEO1; do
        options=()
        if [[ $feature != base ]]; then options+=("-DNEURO_$feature=1"); fi
        "$nvcc" "${flags[@]}" -DNEURO_STRIPE74="$mode" "${options[@]}" \
            -c native/cuda/fullk_kernel.cu -o fullk.o
        "$compiler" -std=c++17 -I"$root/native/include" -I"$cuda/include" -O2 \
            -DMODE="$mode" "${options[@]}" "$here/dispatch.cpp" fullk.o -o dispatch
        ./dispatch
    done
done
for bad in 01 2 typo true -1; do
    if "$nvcc" "${flags[@]}" -DNEURO_STRIPE74="$bad" --cubin native/cuda/fullk_kernel.cu \
            -o bad.cubin >bad.log 2>&1; then
        echo "accepted invalid value $bad" >&2
        exit 1
    fi
    grep -q 'NEURO_STRIPE74 must be exactly' bad.log
done
