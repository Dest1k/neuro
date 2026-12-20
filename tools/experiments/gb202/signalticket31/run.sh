#!/bin/sh
set -eu
if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    echo "usage: sh tools/experiments/gb202/signalticket31/run.sh UPSTREAM_DIR LIB_DIR [BUILD_DIR]" >&2
    exit 2
fi
src=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root=$(CDPATH= cd -- "$src/../../../.." && pwd)
deps=$1
libs=$2
build=${3:-"$root/build/signalticket31"}
mkdir -p "$build/include/neuro" "$build/work"
cp "$root/native/include/neuro/miner_ledger.hpp" "$build/include/neuro/miner_ledger.hpp"
cp "$root/native/host/miner_ledger.cpp" "$build/miner_ledger.cpp"
patch --batch --fuzz=0 -s -d "$build" -p1 < "$root/tools/experiments/gb202/signalnext30/seed_preview.patch"
c++ -std=c++17 -O2 -pthread -ffunction-sections -fdata-sections \
    -I"$build/include" -I"$root/native/include" -I"$root/native" \
    -I"$deps/cppminer/include" -I"$deps/blake3/c" \
    "$src/candidate.cpp" "$build/miner_ledger.cpp" \
    "$root/native/host/mining_job.cpp" "$root/native/proof/pearl_proof.cpp" \
    -Wl,--gc-sections -Wl,--start-group \
    "$libs/libneuro_pearl_input.a" \
    "$libs/libneuro_pearl_donor.a" \
    "$libs/libneuro_fullk_reference.a" \
    "$libs/libneuro_blake3.a" \
    -Wl,--end-group -lm -o "$build/signalticket31"
timeout 60s "$build/signalticket31" "$build/work"
