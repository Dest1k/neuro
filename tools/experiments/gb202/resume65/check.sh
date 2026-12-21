#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
export CUDA_VISIBLE_DEVICES="" RAYON_NUM_THREADS=2
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
mkdir -p "$root/build"
work=$(mktemp -d "$root/build/resume65.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
cmake -S "$root" -B "$work" -DCMAKE_BUILD_TYPE=Release -DCMAKE_SKIP_RPATH=ON \
  -DNEURO_ENABLE_CUDA=OFF -DNEURO_ENABLE_PROOF=ON \
  "-DCMAKE_PROJECT_INCLUDE=$here/probe.cmake"
cmake --build "$work" --parallel 3 --target resume65_ledger
python3 -IBS "$here/check.py" "$work/resume65_ledger" --trials "${1:-16}"
