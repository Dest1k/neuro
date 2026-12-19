#!/bin/sh
set -eu
cd "$(dirname "$0")/../../../.."
b=build/rowprep35-manual
p=tools/experiments/gb202/rowprep35
cmake -S . -B "$b" -DCMAKE_BUILD_TYPE=Release -DNEURO_ENABLE_CUDA=OFF -DNEURO_ENABLE_PROOF=OFF >&2
cmake --build "$b" --target neuro_pearl_input --parallel 4 >&2
case "${1:-check}" in check|pair) mode=${1:-check} ;; *) exit 2 ;; esac
c++ -O3 -std=c++17 -Wall -Wextra -Werror -pedantic -I native/include \
  -I upstream/cppminer/include "$p/$mode.cpp" -L "$b" -lneuro_pearl_input \
  -lneuro_pearl_donor -lneuro_blake3 \
  -Wl,--gc-sections -pthread -o "$b/rowprep35-$mode"
exec "$b/rowprep35-$mode"
