#!/bin/sh
set -eu
cd "$(dirname "$0")/../../../.."
p=tools/experiments/gb202/rowuse47
b=build/rowuse47
mkdir -p "$b"
cmake -S . -B "$b" -DCMAKE_BUILD_TYPE=Release -DNEURO_ENABLE_CUDA=OFF -DNEURO_ENABLE_PROOF=OFF >&2
cmake --build "$b" --target neuro_pearl_input --parallel 4 >&2
patch --batch --fuzz=0 -o "$b/pearl_input.cpp" native/pearl/pearl_input.cpp <"$p/use.patch" >&2
compile_rowuse() {
    c++ -O3 -DBLAKE3_USE_NEON=0 -std=c++17 -Wall -Wextra -Werror -pedantic \
        -I "$b" -I "$p/../rowprep35" -I native/include -I upstream/cppminer/include \
        -I upstream/blake3/c "$@" -L "$b" -lneuro_pearl_donor -lneuro_blake3 \
        -Wl,--gc-sections -pthread
}
compile_rowuse "$p/check.cpp" "$b/libneuro_pearl_input.a" -o "$b/stock"
compile_rowuse -DNEURO_ROWUSE47 "$p/check.cpp" -Wl,--wrap=pearl_fill_random_a_row -o "$b/variant"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
"$b/stock" >"$tmp/stock"
"$b/variant" >"$tmp/variant"
cmp "$tmp/stock" "$tmp/variant"
echo 'Verified identical adapter outputs and panels' >&2
if [ "${1:-check}" = pair ]; then
    compile_rowuse -DNEURO_ROWUSE47 "$p/pair.cpp" -o "$b/pair"
    "$b/pair"
fi
