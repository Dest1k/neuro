#!/bin/sh
# Linux CPU only. Link the real Pearl input adapter, never a CUDA runtime.
set -eu
build=$(realpath "${1:?pass the build directory}")
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
src=${NEURO_NATIVE:-../../../../native}
base="$src/cuda/mining_cuda.cu"
echo "5dbd83b110810eef897507e16aeb8411481d46aec40a5288122e504be3d71a8b  $base" | sha256sum --status -c -
patch -s --batch --forward --fuzz=0 -o "$tmp/mining_cuda.cu" "$base" <packcache85.patch
echo "c914770b2e6a6efa3390e9964b547279097f9ecd71a5f291d6b9290ccf465601  $tmp/mining_cuda.cu" | sha256sum --status -c -
sed -n '/^struct Resident {/,/^};/p
    /^struct Cache {/,/^void ensure_resident(/{ /^void ensure_resident(/!p; }
    /^struct Uploads {/,/^void enqueue_panel(/{ /^void enqueue_panel(/!p; }' \
    "$tmp/mining_cuda.cu" >"$tmp/upload.inc"
"${CXX:-c++}" -std=c++17 -O3 -Wall -Wextra -Werror -I"$tmp" -I"$src/include" \
    -I"$src/cuda" -I"${CUDA_HOME:-/usr/local/cuda}/include" pair.cpp \
    "$build/libneuro_pearl_input.a" "$build/libneuro_pearl_donor.a" \
    "$build/libneuro_blake3.a" -pthread -o "$tmp/pair"
"$tmp/pair"
