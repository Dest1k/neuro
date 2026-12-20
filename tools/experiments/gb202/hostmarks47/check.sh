#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
export CUDA_VISIBLE_DEVICES=
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
cxx=${CXX:-c++}
mkdir -p "$root/build"
work=$(mktemp -d "$root/build/hostmarks47.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
source_file=native/include/neuro/attempt_profile.hpp
mkdir -p "$work/native/include/neuro"
cp "$root/$source_file" "$work/$source_file"
# The normal CUDA dispatch, excluding the independent PININDEX44 variant.
sed -n '/^ *using neuro::host::TranscriptDownload;$/,/^ *return compute_one(nullptr);$/p' \
    "$root/native/host/neuro_miner.cpp" > "$work/compute_one.inc"
test "$(grep -c 'return compute_one(nullptr);' "$work/compute_one.inc")" = 1

flags=(-std=c++17 -O2 -Wall -Wextra -Werror -I"$work" -I"$work/native/include" -I"$root/native/include")
check_mode() {
    local tag=$1 expected=$2
    shift 2
    "$cxx" "${flags[@]}" "$@" "$here/check.cpp" -o "$work/$tag"
    printf '%s ' "$tag" >&2
    timeout 10s "$work/$tag" "$expected"
}

cmp "$root/$source_file" "$work/$source_file"
check_mode stock T
patch --batch --forward --fuzz=0 -s -d "$work" -p1 < "$here/hostmarks47.patch"
check_mode absent T
check_mode disabled T -DNEURO_HOSTMARKS47=0
check_mode enabled H -DNEURO_HOSTMARKS47=1
for bad in 2 on 1+0; do
    if "$cxx" "${flags[@]}" -DNEURO_HOSTMARKS47="$bad" -fsyntax-only \
        -x c++ - <<< '#include "neuro/attempt_profile.hpp"' 2>"$work/invalid.log"; then
        echo "accepted invalid NEURO_HOSTMARKS47=$bad" >&2
        exit 1
    fi
    grep -q 'NEURO_HOSTMARKS47 must be exactly 0 or 1' "$work/invalid.log"
done
