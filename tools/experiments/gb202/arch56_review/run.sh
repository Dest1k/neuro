#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Run in the source root, with the regular offline Linux proof prerequisites.
set -euo pipefail
N=$(pwd -P)
test -d "$N/build/proof-target"
bwrap --die-with-parent --unshare-net --unshare-pid --ro-bind / / \
  --tmpfs /tmp --tmpfs "$N/build" --ro-bind "$N/build/proof-target" "$N/build/proof-target" \
  --dev /dev --proc /proc --chdir "$N" --clearenv --setenv PATH /usr/local/bin:/usr/bin:/bin \
  --setenv HOME /tmp -- /bin/bash -e <<'SH'
cmake -S . -B build/arch56-review -DNEURO_ENABLE_PROOF=ON \
    -DNEURO_ENABLE_CUDA=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build build/arch56-review --target neuro_mining_job -j2
c++ -O2 -std=c++17 -Inative -Inative/include -Iupstream/cppminer/include -Iupstream/blake3/c \
    tools/experiments/gb202/arch56_review/revoke.cpp -Lbuild/arch56-review \
    -lneuro_mining_job -lneuro_pearl_proof -lneuro_pearl_input -lneuro_pearl_donor \
    -lneuro_blake3 -lneuro_fullk_reference \
    build/proof-target/x86_64-unknown-linux-gnu/release/libcp_proof_ffi.a \
    -lneuro_compute_suspend -lpthread -ldl -lm -o /tmp/revoke
/tmp/revoke
SH
