#!/bin/sh
set -eu
if [ "$#" -lt 3 ] || [ "$#" -gt 4 ]; then
    echo "usage: sh tools/experiments/gb202/signalhand33/run.sh UPSTREAM_DIR LIB_DIR PROOF_LIB [BUILD_DIR]" >&2
    exit 2
fi
src=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root=$(CDPATH= cd -- "$src/../../../.." && pwd)
deps=$1
libs=$2
proof=$3
build=${4:-"$root/build/signalhand33"}
expected=ec83365439f9e08a39e0af9d3e322833836a2ff46b3c411a92eabe388754faed
printf '%s  %s\n' "$expected" "$proof" | sha256sum --status -c - || {
    echo 'unexpected proof archive SHA-256' >&2
    exit 1
}
mkdir -p "$build/work"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/include/neuro" "$tmp/host"
cp "$root/native/include/neuro/mining_job.hpp" "$tmp/include/neuro/"
cp "$root/native/host/mining_job.cpp" "$tmp/host/"
patch --batch --forward --fuzz=0 -s -d "$tmp" -p1 <"$src/forecast.patch"
compile() {
    c++ -std=c++17 -O2 -Wall -Wextra -Werror -pthread \
        -I"$tmp/include" -I"$root/native/include" -I"$root/native" -I"$root/native/host" \
        -I"$deps/cppminer/include" -I"$deps/blake3/c" "$@"
}
compile -c "$src/candidate.cpp" -o "$tmp/test.o"
compile -Wno-error=missing-field-initializers -c "$tmp/host/mining_job.cpp" -o "$tmp/job.o"
compile -c "$root/native/host/miner_ledger.cpp" -o "$tmp/ledger.o"
c++ -pthread "$tmp/test.o" "$tmp/job.o" "$tmp/ledger.o" \
    -Wl,--wrap=_ZN5neuro5pearl14prepare_zero_bERKNS0_7RequestERKSt8functionIFvvEE \
    -Wl,--start-group \
    "$libs/libneuro_pearl_input.a" "$libs/libneuro_pearl_proof.a" \
    "$libs/libneuro_pearl_donor.a" "$libs/libneuro_fullk_reference.a" \
    "$libs/libneuro_blake3.a" "$libs/libneuro_compute_suspend.a" \
    "$proof" -Wl,--end-group -lgcc_s -lutil -lrt -lm -ldl -lc -o "$build/signalhand33"
timeout 60s "$build/signalhand33" "$build/work"
