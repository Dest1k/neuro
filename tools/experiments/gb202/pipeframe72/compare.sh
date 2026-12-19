#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Run from a disposable source tree with pipeframe.patch already applied.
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
    "$compiler" "${flags[@]}" -DNEURO_PIPEFRAME72="$mode" -c native/host/inference_gate.cpp -o "$obj"
    "$compiler" "${flags[@]}" -DPIPEALLOC_COUNT -Wl,--wrap=read -Wl,--wrap=__read_chk \
        "$here/../pipecpu9/alloc.cpp" "$obj" -o "$build/count$mode"
    "$compiler" "${flags[@]}" "$here/../pipecpu9/alloc.cpp" "$obj" -o "$build/plain$mode"
    counts=$("$build/count$mode")
    echo "mode=$mode $counts" >&2
    if [[ $mode == 0 ]]; then
        [[ $counts == 'empty=20000 allocs=20000 frees=20000 bytes='* ]]
    else
        [[ $counts == 'empty=20000 allocs=0 frees=0 bytes=0' ]]
    fi
done
echo 'pair,order,off_ns,on_ns'
for i in {1..8}; do
    if (( i % 2 )); then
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
