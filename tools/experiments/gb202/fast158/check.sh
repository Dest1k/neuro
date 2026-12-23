#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Rebuild from tracked sources. Only host code and local pipes are used.
set -euo pipefail
export CUDA_VISIBLE_DEVICES=""
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
mkdir bounded
cd bounded
patch --batch --fuzz=0 -s -o gate.cpp "$root/native/host/inference_gate.cpp" -i "$here/../fleet146/gate.patch"
patch --batch --fuzz=0 -s -o gate.hpp "$root/native/include/neuro/inference_gate.hpp" -i "$here/../fleet146/gate_api.patch"
patch --batch --fuzz=0 -s -p1 < "$here/../renew150/bounded.patch"
cd ..
cp -r bounded fast
patch -d fast --batch --fuzz=0 -s -p1 < "$here/fast.patch"
sha256sum --quiet -c - <<'HASH'
374d460a364018e478972a5cb7fdd172ec1b13667f6dbadea743b2b55e1566d0  bounded/gate.cpp
0f4ae2be6d112f40ed0e129849f11b911ec65a645b1f7f076fa5020d82cca97b  bounded/gate.hpp
f6d2ba04577b1020ab4b1ecaefa778210c95cb5fd4af5fa0abc7f1a7aafe4fd4  fast/gate.cpp
f3b1875691ff8f39b90d8556904cfff96baa294cfd73297955688394bcfefc52  fast/gate.hpp
HASH
for mode in bounded fast; do
    mkdir "$mode/neuro"
    cp "$mode/gate.hpp" "$mode/neuro/inference_gate.hpp"
    g++ -std=c++17 -O2 -I"$mode" -c "$mode/gate.cpp" -o "$mode/gate.o"
    g++ -std=c++17 -O2 -I"$mode" "$mode/gate.o" "$here/../renew150/test_gate.cpp" \
        -Wl,--wrap=_ZNSt6chrono3_V212steady_clock3nowEv,--wrap=_ZNSt6chrono3_V212system_clock3nowEv -o "$mode/test"
    timeout 15s "$mode/test" > "$mode/result"
done
cmp bounded/result fast/result
python3 -IBS - <<'PY'
from pathlib import Path
cases = "quiet fresh at349 gap mono wall rollback hold trim later rate skip partial eof burst".split()
expected = [f"{name}={int(i < 3)}" for i, name in enumerate(cases)]
if Path("fast/result").read_text().splitlines() != expected:
    raise SystemExit("unexpected admission or cancellation")
print("15 pipe scenarios agree with bounded and expected outcomes")
PY
g++ -std=c++17 -O2 -Ifast fast/gate.o "$here/verify.cpp" -o verify
timeout 15s ./verify
if [[ ${1:-} == --measure ]]; then
    for mode in bounded fast; do
        g++ -std=c++17 -O3 -DNDEBUG -I"$mode" "$mode/gate.cpp" "$here/../panel155/bench.cpp" -o "$mode/bench"
    done
    python3 -IBS "$here/compare.py" --measure "${2:?use an absolute output filename}"
fi
