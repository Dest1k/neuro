#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Linux, CUDA 13, SM120. Only the CPU dispatch test is executed.
set -euo pipefail
export CUDA_VISIBLE_DEVICES=
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
nvcc=$(command -v "${NVCC:-nvcc}")
cuda=${CUDA_HOME:-$(dirname "$(dirname "$(readlink -f "$nvcc")")")}
cxx=${CUDAHOSTCXX:-${CXX:-g++}}
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
source_file=native/cuda/jackpot.cu
mkdir -p native/cuda
cp "$root/$source_file" "$source_file"
includes=(-I"$root/native/include" -I"$root/native/cuda")
flags=(-ccbin="$cxx" -std=c++17 -O3 -DNDEBUG '--generate-code=arch=compute_120,code=[sm_120]' "${includes[@]}")
"$cxx" -std=c++17 -O2 -Wall -Wextra -Werror -I"$cuda/include" "${includes[@]}" \
    -c "$here/dispatch.cpp" -o dispatch.o

check_mode() {
    local tag=$1 expected=$2 section
    shift 2
    "$nvcc" "${flags[@]}" "$@" -c "$source_file" -o "$tag.o"
    cuobjdump -xelf all "$tag.o" > "$tag.log"
    if [[ $tag != stock ]]; then
        cmp stock.1.sm_120.cubin "$tag.1.sm_120.cubin"
    fi
    for section in .text .text.startup .text.unlikely; do
        objcopy --dump-section "$section=$tag$section" "$tag.o" scratch.o
        test -s "$tag$section"
        if [[ $tag != stock && $expected == 0 ]]; then
            cmp "stock$section" "$tag$section"
        fi
    done
    "$cxx" dispatch.o "$tag.o" -o "$tag"
    echo "$tag"
    timeout 10s "./$tag" "$expected"
}

check_mode stock 0
patch --batch --forward --fuzz=0 -p1 < "$here/scanwidth96.patch"
check_mode absent 0
check_mode W0 0 -DNEURO_SCANWIDTH96=0
check_mode W1 1 -DNEURO_SCANWIDTH96=1

for value in 2 typo 01 1U 2-1 '0&&typo' true -1 '(1)'; do
    if "$nvcc" "${flags[@]}" "-DNEURO_SCANWIDTH96=$value" -c "$source_file" -o bad.o > bad.log 2>&1; then
        echo "accepted invalid value $value" >&2
        exit 1
    fi
    grep -Fq 'NEURO_SCANWIDTH96 must be exactly 0 or 1' bad.log || { cat bad.log; exit 1; }
    echo "rejected $value"
done
