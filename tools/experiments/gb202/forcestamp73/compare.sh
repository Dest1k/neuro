#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Run from a disposable source tree with forcestamp.patch already applied.
set -euo pipefail
export CUDA_VISIBLE_DEVICES=""
here=$(cd "$(dirname "$0")" && pwd)
build=$(mktemp -d)
trap 'rm -rf -- "$build"' EXIT
compiler=${CXX:-c++}
flags=(-std=gnu++17 -O3 -DNDEBUG -pthread -Inative/include
       -DNEURO_BATCHRES62=1 -DNEURO_BATCHRESET65=1 -DNEURO_BATCHDIRECT66=1)
for mode in 0 1; do
    obj="$build/gate$mode.o"
    "$compiler" "${flags[@]}" -DNEURO_FORCESTAMP73="$mode" -c native/host/inference_gate.cpp -o "$obj"
    "$compiler" "${flags[@]}" "$here/../pipeclock22/clock.cpp" "$obj" \
        -Wl,--wrap=read,--wrap=__read_chk,--wrap=_ZNSt6chrono3_V212steady_clock3nowEv,--wrap=_ZNSt6chrono3_V212system_clock3nowEv \
        -o "$build/count$mode"
    "$compiler" "${flags[@]}" "$here/../pipecpu9/alloc.cpp" "$obj" -o "$build/plain$mode"
    "$compiler" "${flags[@]}" -DMODE="$mode" "$here/trace.cpp" "$obj" \
        -Wl,--wrap=read,--wrap=__read_chk,--wrap=_ZNSt6chrono3_V212steady_clock3nowEv,--wrap=_ZNSt6chrono3_V212system_clock3nowEv \
        -o "$build/trace$mode"
    (cd "$build" && ./trace"$mode" && ./trace"$mode" proof) >&2
    "$build/count$mode" counted "$build/counts$mode" >&2
    python3 -IB - "$build/counts$mode/result.json" "$mode" <<'PYTEST'
import json
import sys
from pathlib import Path

row = json.loads(Path(sys.argv[1]).read_text())
assert row["iterations"] == row["wall_calls"] == row["reads"] == row["empty_reads"] == 20000
assert row["steady_calls"] == (3 - int(sys.argv[2])) * row["iterations"]
PYTEST
done
shift_order=0
case "${1:-}" in
    reverse) shift_order=1 ;;
    "") ;;
    *) exit 2 ;;
esac
echo 'pair,order,off_ns,on_ns'
for i in {1..8}; do
    if (( (i + shift_order) % 2 )); then
        a=$("$build/plain0")
        b=$("$build/plain1")
        order=AB
    else
        b=$("$build/plain1")
        a=$("$build/plain0")
        order=BA
    fi
    echo "$i,$order,$a,$b"
done
