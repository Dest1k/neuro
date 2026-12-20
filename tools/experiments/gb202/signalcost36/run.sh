#!/bin/sh
set -eu
if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    echo "usage: sh tools/experiments/gb202/signalcost36/run.sh UPSTREAM_DIR LIB_DIR [BUILD_DIR]" >&2
    exit 2
fi
src=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root=$(CDPATH= cd -- "$src/../../../.." && pwd)
deps=$1
libs=$2
build=${3:-"$root/build/signalcost36"}
mkdir -p "$build"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cp "$root/native/pearl/pearl_input.cpp" "$tmp/"
patch --batch --forward --fuzz=0 -s -d "$tmp" -p1 < "$src/adapter.patch"
c++ -std=c++17 -O2 -Wall -Wextra -Werror -pthread \
    -I"$tmp" -I"$root/native/include" -I"$root/native" \
    -I"$deps/cppminer/include" -I"$deps/blake3/c" \
    "$src/candidate.cpp" \
    -Wl,--start-group \
    "$libs/libneuro_pearl_donor.a" \
    "$libs/libneuro_fullk_reference.a" \
    "$libs/libneuro_blake3.a" \
    -Wl,--end-group -lm -o "$build/signalcost36"
timeout 120s "$build/signalcost36" "$build/raw.csv"
python3 -IBS "$src/summarize.py" "$build/raw.csv"
