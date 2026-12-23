#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Run after building the FLEET146 Linux CPU fixture.
set -euo pipefail
export CUDA_VISIBLE_DEVICES="" RAYON_NUM_THREADS=2
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$root/build/f146host"
sha256sum --quiet -c - <<'HASH'
de1a8707294ce2805dc7ea62f12d903a88e8f504a0b0297a048238d597cd8cb0  fleet146_engine.cpp
1d473ff984ab37eacd2e2f4beaf8bce5a10a39dc69723abb1c6426060dbcd633  fleet146_gate.cpp
8fd3787f3a2560fd8e8ed907db36d728d7d4789ee3569efd32e395095a5338ac  include/neuro/inference_gate.hpp
HASH
mkdir "$tmp/neuro"
cp include/neuro/inference_gate.hpp "$tmp/neuro/"
cp fleet146_gate.cpp "$tmp/gate.cpp"
cp fleet146_engine.cpp "$tmp/engine.cpp"
for patchfile in drain engine; do
    patch --batch -s --fuzz=0 -d "$tmp" -p1 < "$here/$patchfile.patch"
done

case ${1:-} in
    --mixed)
        cp "$tmp/neuro/inference_gate.hpp" "$tmp/gate.hpp"
        patch --batch -s --fuzz=0 -d "$tmp" -p1 < "$here/../renew150/bounded.patch"
        mv "$tmp/gate.hpp" "$tmp/neuro/inference_gate.hpp"
        ;;
    "") ;;
    *) echo "usage: check.sh [--mixed]" >&2; exit 2 ;;
esac

flags=(-std=gnu++17 -O2 -DNDEBUG -DBLAKE3_USE_NEON=0 -I"$tmp" -I"$here"
       -I"$root/native/host" -Iinclude -I"$root/native/include"
       -I"$root/upstream/cppminer/include" -I"$root/upstream/blake3/c" -I"$root/native")
libs=(-Wl,--gc-sections libfleet146_engine.a libneuro_pool_session.a libneuro_pool_wire.a
      libneuro_search_journal.a libneuro_mining_job.a libneuro_pearl_proof.a libneuro_pearl_input.a
      libneuro_pearl_donor.a libneuro_fullk_reference.a
      ../proof-target/x86_64-unknown-linux-gnu/release/libcp_proof_ffi.a
      -lgcc_s -lutil -lrt -lpthread -lm -ldl -lc libneuro_compute_suspend.a libneuro_blake3.a)
g++ "${flags[@]}" -c "$tmp/gate.cpp" -o "$tmp/gate.o"
if [[ ${1:-} == --mixed ]]; then
    g++ "${flags[@]}" "$tmp/gate.o" "$here/test_mix.cpp" "${libs[@]}" -o "$tmp/mixed"
    cd "$tmp"
    timeout 40s ./mixed
    exit 0
fi
g++ "${flags[@]}" "$tmp/gate.o" "$here/test_drain.cpp" "${libs[@]}" -o "$tmp/drain"
g++ "${flags[@]}" "$tmp/gate.o" "$tmp/engine.cpp" "$here/../fleet146/test_engine.cpp" \
    "${libs[@]}" -o "$tmp/engine"
cd "$tmp"
timeout 30s ./drain
timeout 30s ./engine
