#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Run after building the FLEET146 Linux CPU fixture in build/f146host.
set -euo pipefail
export CUDA_VISIBLE_DEVICES="" RAYON_NUM_THREADS=2
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
build="$root/build/f146host"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$build"
sha256sum --quiet -c - <<'HASH'
de1a8707294ce2805dc7ea62f12d903a88e8f504a0b0297a048238d597cd8cb0  fleet146_engine.cpp
1d473ff984ab37eacd2e2f4beaf8bce5a10a39dc69723abb1c6426060dbcd633  fleet146_gate.cpp
8fd3787f3a2560fd8e8ed907db36d728d7d4789ee3569efd32e395095a5338ac  include/neuro/inference_gate.hpp
HASH
for name in drain engine; do
    mkdir -p "$tmp/$name/neuro"
    cp include/neuro/inference_gate.hpp "$tmp/$name/gate.hpp"
    cp include/neuro/inference_gate.hpp "$tmp/$name/neuro/inference_gate.hpp"
    cp fleet146_gate.cpp "$tmp/$name/gate.cpp"
    patch --batch -s --fuzz=0 -d "$tmp/$name" -p1 < "$here/../drain157/drain.patch"
    cp "$tmp/$name/neuro/inference_gate.hpp" "$tmp/$name/gate.hpp"
    patch --batch -s --fuzz=0 -d "$tmp/$name" -p1 < "$here/../renew150/bounded.patch"
    cp "$tmp/$name/gate.hpp" "$tmp/$name/neuro/inference_gate.hpp"
done
cp fleet146_engine.cpp "$tmp/engine/engine.cpp"
patch --batch -s --fuzz=0 -d "$tmp/engine" -p1 < "$here/../drain157/engine.patch"

common=(-std=gnu++17 -O2 -DNDEBUG -DBLAKE3_USE_NEON=0 -I"$here/../drain157"
       -I"$root/native/host" -Iinclude -I"$root/native/include"
       -I"$root/upstream/cppminer/include" -I"$root/upstream/blake3/c" -I"$root/native")
libs=(-Wl,--gc-sections libfleet146_engine.a libneuro_pool_session.a libneuro_pool_wire.a
      libneuro_search_journal.a libneuro_mining_job.a libneuro_pearl_proof.a libneuro_pearl_input.a
      libneuro_pearl_donor.a libneuro_fullk_reference.a
      ../proof-target/x86_64-unknown-linux-gnu/release/libcp_proof_ffi.a
      -lgcc_s -lutil -lrt -lpthread -lm -ldl -lc libneuro_compute_suspend.a libneuro_blake3.a)
g++ -I"$tmp/drain" "${common[@]}" -c "$tmp/drain/gate.cpp" -o "$tmp/drain/gate.o"
g++ -I"$tmp/drain" "${common[@]}" "$tmp/drain/gate.o" "$here/../drain157/test_drain.cpp" \
    "${libs[@]}" -o "$tmp/drain/test"
g++ -I"$tmp/engine" "${common[@]}" -c "$tmp/engine/gate.cpp" -o "$tmp/engine/gate.o"
g++ -I"$tmp/engine" "${common[@]}" "$tmp/engine/gate.o" "$tmp/engine/engine.cpp" \
    "$here/test_engine.cpp" "${libs[@]}" -o "$tmp/engine/test"
cd "$tmp"
timeout 60s "$tmp/drain/test"
timeout 300s "$tmp/engine/test"
