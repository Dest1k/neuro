#!/bin/bash
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd)
base=$(cd "$here/../../.." && pwd)
archive=$(realpath "$1")
mkdir -p "$2"
cd "$2"
export TMPDIR="$PWD"
donor="$base/upstream/cppminer"
blake="$base/upstream/blake3"
test "$(git -C "$donor" rev-parse HEAD)" = 5b68506af5e6433ee5c25aa9e6fbb00b537590aa
test "$(git -C "$blake" rev-parse HEAD)" = 93a431c78a52d7ccf0f366f106467f5070e6075e
git --no-optional-locks -C "$donor" diff --exit-code HEAD -- src/common/cp_noise.c include/cp_noise.h
set -- -DBLAKE3_USE_NEON=0 -O3 -ffunction-sections -fdata-sections -I"$base/native/include" -I"$donor/include" -I"$blake/c"
cc -std=gnu11 -DNEURO_BOUNDED_HOST=1 "$donor/src/common/cp_noise.c" -c -o cp_noise.o "$@"
c++ -std=gnu++17 -Wall -Wextra -pthread "$@" "$here/donor.cpp" "$base/native/pearl/pearl_input.cpp" cp_noise.o "$archive" -Wl,--gc-sections,--wrap=pearl_fuse_noise_row_b_buf -o probe
./probe | tee results.txt
sha256sum -c "$here/fixture.sha256"
python3 -IB "$here/generate.py" .
c++ -O3 -std=c++17 -Wall -Wextra -Werror -Wno-unknown-pragmas layout_test.cpp -o layout_test
./layout_test .
python3 -IB "$here/bank_check.py" .
