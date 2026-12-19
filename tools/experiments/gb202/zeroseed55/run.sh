#!/bin/sh
# Host only. Build three separate adapters against the same donor.
set -eu
cd "$(dirname "$0")/../../../.."
p=tools/experiments/gb202/zeroseed55
q=tools/experiments/gb202/zerocopy54
b=build/zeroseed55
cxx=${CXX:-c++}
cmake -S . -B "$b" -DCMAKE_BUILD_TYPE=Release -DNEURO_ENABLE_CUDA=OFF -DNEURO_ENABLE_PROOF=OFF
cmake --build "$b" --target neuro_pearl_donor neuro_blake3 neuro_fullk_reference --parallel 4
set -- -O3 -DBLAKE3_USE_NEON=0 -DNEURO_BOUNDED_HOST=1 -ffunction-sections -fdata-sections \
    -I upstream/cppminer/include -I upstream/blake3/c -I native/include
"${CC:-cc}" -std=c11 -isystem upstream/cppminer/src/common "$@" -c "$p/export.c" -o "$b/export.o"
patch --batch --fuzz=0 -o "$b/probe.cpp" "$q/probe.cpp" <"$p/probe.patch"
patch --batch --fuzz=0 -o "$b/copy.cpp" native/pearl/pearl_input.cpp <"$q/adapter.patch"
patch --batch --fuzz=0 -o "$b/seed.cpp" native/pearl/pearl_input.cpp <"$p/adapter.patch"
set -- "$@" -std=c++17 -Wall -Wextra -Werror -I "$p" -I "$q"
"$cxx" "$@" -c "$b/probe.cpp" -o "$b/probe.o"
for variant in stock copy seed; do
    adapter="$b/$variant.cpp"
    if [ "$variant" = stock ]; then adapter=native/pearl/pearl_input.cpp; fi
    "$cxx" "$@" "$adapter" "$b/probe.o" "$b/export.o" -L"$b" -lneuro_pearl_donor \
        -lneuro_fullk_reference -lneuro_blake3 -Wl,--gc-sections -pthread -lm \
        -Wl,--wrap=neuro_zero_seed55 -Wl,--wrap=neuro_zero_copy54 \
        -Wl,--wrap=pearl_matrix_hash_from_tree -o "$b/$variant"
done
timeout 15s "$b/seed" cancel replay
"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror -isystem upstream/cppminer/src/common \
    -I upstream/cppminer/include -I upstream/blake3/c -ffunction-sections -fdata-sections \
    "$p/check.c" -L"$b" -lneuro_blake3 -Wl,--gc-sections \
    -Wl,--wrap=malloc -Wl,--wrap=calloc -Wl,--wrap=realloc -lm -o "$b/check"
timeout 20s "$b/check"
cmake --build "$b" --target neuro_fullk_warp --parallel 4
"$cxx" "$@" -I native "$b/seed.cpp" native/tests/pearl_input_test.cpp "$b/export.o" \
    -L"$b" -lneuro_fullk_reference -lneuro_fullk_warp -lneuro_pearl_donor -lneuro_blake3 \
    -Wl,--gc-sections -pthread -lm -o "$b/adapter-test"
timeout 45s "$b/adapter-test"
