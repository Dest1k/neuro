#!/bin/sh
# Linux, host-only. No CUDA runtime, production journal or pool.
set -eu
cd "$(dirname "$0")/../../../.."
p=tools/experiments/gb202/zerocopy54
b=build/zerocopy54
cxx=${CXX:-c++}
cmake -S . -B "$b" -DCMAKE_BUILD_TYPE=Release -DNEURO_ENABLE_CUDA=OFF -DNEURO_ENABLE_PROOF=OFF
cmake --build "$b" --target neuro_pearl_donor neuro_blake3 neuro_fullk_reference --parallel 4
set -- -O3 -DBLAKE3_USE_NEON=0 -DNEURO_BOUNDED_HOST=1 -ffunction-sections -fdata-sections \
    -I upstream/cppminer/include -I upstream/blake3/c -I native/include
"${CC:-cc}" -std=c11 -I upstream/cppminer/src/common "$@" -c "$p/export.c" -o "$b/export.o"
patch --batch --fuzz=0 -o "$b/pearl_input.cpp" native/pearl/pearl_input.cpp <"$p/adapter.patch"
set -- "$@" -std=c++17 -Wall -Wextra -Werror -I "$p"
"$cxx" "$@" -c "$p/probe.cpp" -o "$b/probe.o"
for variant in stock copy; do
    adapter=native/pearl/pearl_input.cpp
    if [ "$variant" = copy ]; then adapter="$b/pearl_input.cpp"; fi
    "$cxx" "$@" "$adapter" "$b/probe.o" "$b/export.o" -L"$b" -lneuro_pearl_donor \
        -lneuro_fullk_reference -lneuro_blake3 -Wl,--gc-sections -pthread -lm \
        -Wl,--wrap=neuro_zero_copy54 -Wl,--wrap=pearl_matrix_hash_from_tree -o "$b/$variant"
done
"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -I upstream/cppminer/include \
    "$p/check.c" "$b/export.o" -L"$b" -lneuro_blake3 -Wl,--gc-sections \
    -Wl,--wrap=malloc -Wl,--wrap=calloc -Wl,--wrap=free -lm -o "$b/check"
timeout 20s "$b/check"
