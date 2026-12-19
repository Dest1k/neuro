#!/bin/sh
# Run after sh tools/experiments/gb202/rowpend48/run.sh rowtrim50
set -eu
cd "$(dirname "$0")/../../../.."
b=build/rowtrim50
test -s "$b/row.inc"
"${CXX:-c++}" -std=c++17 -O3 -Wall -Wextra -Werror -pedantic \
    -DBLAKE3_USE_NEON=0 -DNEURO_ROWUSE47=1 -I "$b" -I native/include \
    -I upstream/cppminer/include -I upstream/blake3/c \
    tools/experiments/gb202/rowtrim50/pair.cpp \
    -L "$b" -lneuro_pearl_donor -lneuro_blake3 -Wl,--gc-sections -pthread -o "$b/pair"
timeout 20s "$b/pair"
