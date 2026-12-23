#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Run after building the SETTLE166 Linux CPU targets. No device or external pool.
set -euo pipefail
export CUDA_VISIBLE_DEVICES="" RAYON_NUM_THREADS=2
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$root/build/settle166host"
grep -qx 'NEURO_ENABLE_CUDA:BOOL=OFF' CMakeCache.txt
sha256sum --quiet -c - <<'HASH'
8589c00bc5ba4a0b83b06b10713cb543e092f5e72a0ba5cbf0d4d1e49f3bf6be  fleet146_engine.cpp
a1cecf5aae0e933ab364d83cda97cb4ee090a053ba619f94d1eef56736248925  fleet146_ledger.cpp
d37eaf847e746ffe3a9e1ff0ee6b0fac022e0791c648d91dbccb31036adcee2c  include/neuro/miner_ledger.hpp
da23b894435f26d80c190f2b96d12292d2d2723531a4f94697774342e0c937f4  fleet146_gate.cpp
c0cce1323409126aa005187ceb8e179cd4c0803512157296f72fbc105ec711a9  include/neuro/inference_gate.hpp
HASH
cp fleet146_engine.cpp "$tmp/engine.cpp"
cp fleet146_ledger.cpp "$tmp/ledger.cpp"
cp include/neuro/miner_ledger.hpp "$tmp/ledger.hpp"
cp "$here/../cancel141/test_suffix.cpp" "$tmp/test_suffix.cpp"
patch --batch --forward -s --fuzz=0 -p1 -d "$tmp" < "$here/../recur163/recur.patch"
mkdir "$tmp/neuro"
mv "$tmp/ledger.hpp" "$tmp/neuro/miner_ledger.hpp"

flags=(-std=gnu++17 -O3 -DNDEBUG -DBLAKE3_USE_NEON=0 -I"$tmp" -I"$here/../drain157"
       -I"$root/native/host" -Iinclude -I"$root/native/include"
       -I"$root/upstream/cppminer/include" -I"$root/upstream/blake3/c" -I"$root/native")
wrap=(-Wl,--gc-sections,--wrap=rename,--wrap=fsync
      -Wl,--wrap=_ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE
      -Wl,--wrap=_ZN5neuro4host11MinerLedger13cancel_suffixEmjj)
libs=("${wrap[@]}" libfleet146_engine.a libneuro_pool_session.a
      libneuro_pool_wire.a libneuro_search_journal.a libneuro_mining_job.a libneuro_pearl_proof.a
      libneuro_pearl_input.a libneuro_pearl_donor.a libneuro_fullk_reference.a
      ../proof-target/x86_64-unknown-linux-gnu/release/libcp_proof_ffi.a
      -lgcc_s -lutil -lrt -lpthread -lm -ldl -lc libneuro_compute_suspend.a libneuro_blake3.a)

g++ "${flags[@]}" -c "$tmp/ledger.cpp" -o "$tmp/ledger.o"
g++ "${flags[@]}" -c "$tmp/engine.cpp" -o "$tmp/engine.o"
g++ "${flags[@]}" -c "$here/test_engine.cpp" -o "$tmp/test_engine.o"
g++ "$tmp/test_engine.o" "${libs[@]}" -o "$tmp/ordinary"
g++ "$tmp/test_engine.o" "$tmp/engine.o" "$tmp/ledger.o" "${libs[@]}" -o "$tmp/recur163"
cd "$tmp"
timeout 180s ./ordinary ordinary
timeout 180s ./recur163 recur163
