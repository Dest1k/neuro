#!/bin/sh
set -eu
if [ "$#" -lt 3 ] || [ "$#" -gt 4 ]; then
    echo "usage: sh tools/experiments/gb202/signaladmit32/run.sh UPSTREAM_DIR LIB_DIR PROOF_LIB [BUILD_DIR]" >&2
    exit 2
fi
src=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root=$(CDPATH= cd -- "$src/../../../.." && pwd)
deps=$1
libs=$2
proof=$3
build=${4:-"$root/build/signaladmit32"}
expected=ec83365439f9e08a39e0af9d3e322833836a2ff46b3c411a92eabe388754faed
printf '%s  %s\n' "$expected" "$proof" | sha256sum --status -c - || {
    echo 'unexpected proof archive SHA-256' >&2
    exit 1
}
mkdir -p "$build/work"
c++ -std=c++17 -O2 -Wall -Wextra -Werror -pthread \
    -I"$root/native/include" -I"$root/native" \
    -I"$deps/cppminer/include" -I"$deps/blake3/c" \
    "$src/candidate.cpp" \
    -Wl,--start-group \
    "$libs/libneuro_mining_job.a" \
    "$libs/libneuro_miner_ledger.a" \
    "$libs/libneuro_pearl_input.a" \
    "$libs/libneuro_pearl_proof.a" \
    "$libs/libneuro_pearl_donor.a" \
    "$libs/libneuro_fullk_reference.a" \
    "$libs/libneuro_blake3.a" \
    "$libs/libneuro_compute_suspend.a" \
    "$proof" \
    -Wl,--end-group -lgcc_s -lutil -lrt -lpthread -lm -ldl -lc -o "$build/signaladmit32"
timeout 60s "$build/signaladmit32" "$build/work"
