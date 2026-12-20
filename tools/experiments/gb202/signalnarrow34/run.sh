#!/bin/sh
set -eu
if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    echo "usage: sh tools/experiments/gb202/signalnarrow34/run.sh UPSTREAM_DIR LIB_DIR [BUILD_DIR]" >&2
    exit 2
fi
src=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root=$(CDPATH= cd -- "$src/../../../.." && pwd)
deps=$1
libs=$2
build=${3:-"$root/build/signalnarrow34"}
mkdir -p "$build"
c++ -std=c++17 -O2 -Wall -Wextra -Werror -pthread \
    -I"$root/native/include" -I"$root/native" \
    -I"$deps/cppminer/include" -I"$deps/blake3/c" \
    "$src/candidate.cpp" \
    -Wl,--start-group \
    "$libs/libneuro_pearl_input.a" \
    "$libs/libneuro_pearl_donor.a" \
    "$libs/libneuro_fullk_reference.a" \
    "$libs/libneuro_blake3.a" \
    -Wl,--end-group -lm -o "$build/signalnarrow34"
timeout 60s "$build/signalnarrow34"
