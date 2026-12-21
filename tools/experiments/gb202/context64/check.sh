#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../../../.." && pwd)
mkdir -p "$ROOT/build/context64"
c++ -std=c++17 -O2 -ffunction-sections -fdata-sections -Wl,--gc-sections \
  -I"$ROOT/tools/experiments/gb202/context64/include" \
  -I"$ROOT/native/include" -I"$ROOT/native/cuda" -I"$ROOT/native" \
  "$ROOT/tools/experiments/gb202/context64/context_persistence.cpp" \
  "$ROOT/native/host/compute_suspend.cpp" -pthread \
  -o "$ROOT/build/context64/context_persistence"
"$ROOT/build/context64/context_persistence"
c++ -std=c++17 -O2 -ffunction-sections -fdata-sections -Wl,--gc-sections \
  -I"$ROOT/native/include" -I"$ROOT/native" \
  "$ROOT/tools/experiments/gb202/context64/suspend_smoke.cpp" \
  "$ROOT/native/host/compute_suspend.cpp" -pthread \
  -o "$ROOT/build/context64/suspend_smoke"
"$ROOT/build/context64/suspend_smoke"
