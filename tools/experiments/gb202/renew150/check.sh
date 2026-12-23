#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Regenerate only the two isolated FLEET146 inputs and exercise three CPU variants.
set -euo pipefail
export CUDA_VISIBLE_DEVICES=""
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
patch --batch --fuzz=0 -s -o gate.cpp "$root/native/host/inference_gate.cpp" -i "$here/../fleet146/gate.patch"
patch --batch --fuzz=0 -s -o gate.hpp "$root/native/include/neuro/inference_gate.hpp" -i "$here/../fleet146/gate_api.patch"
sha256sum --quiet -c - <<'HASH'
1d473ff984ab37eacd2e2f4beaf8bce5a10a39dc69723abb1c6426060dbcd633  gate.cpp
8fd3787f3a2560fd8e8ed907db36d728d7d4789ee3569efd32e395095a5338ac  gate.hpp
HASH
for mode in original proposal bounded; do
    mkdir -p "$mode/neuro"
    cp gate.cpp gate.hpp "$mode"
    (
        cd "$mode"
        if [[ $mode != original ]]; then
            patch --batch -s --fuzz=0 -p1 < "$here/$mode.patch"
        fi
        cp gate.hpp neuro/inference_gate.hpp
        g++ -std=c++17 -O2 -I. gate.cpp "$here/test_gate.cpp" -o test \
            -Wl,--wrap=_ZNSt6chrono3_V212steady_clock3nowEv,--wrap=_ZNSt6chrono3_V212system_clock3nowEv
        timeout 10s ./test > result
    )
done
paste original/result proposal/result bounded/result
python3 -IBS - <<'PY'
from pathlib import Path
expected = {
    'original': {'quiet', 'wall', 'rollback'},
    'proposal': {'quiet', 'fresh', 'at349', 'gap', 'mono', 'wall', 'rollback', 'burst'},
    'bounded': {'quiet', 'fresh', 'at349'},
}
for variant, allowed in expected.items():
    rows = (Path(variant) / 'result').read_text().splitlines()
    results = dict(row.split('=') for row in rows)
    if len(rows) != 15 or len(results) != 15 or any(
            flag != str(int(name in allowed)) for name, flag in results.items()):
        raise SystemExit(f'{variant} changed: {results}')
PY
