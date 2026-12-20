#!/bin/sh
# Linux, GCC, GNU ld. No CUDA runtime or device calls.
set -eu
build=$(realpath "${1:?pass the build directory}")
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
src=${NEURO_NATIVE:-../../../../native}
original="$src/cuda/mining_cuda.cu"
echo "5dbd83b110810eef897507e16aeb8411481d46aec40a5288122e504be3d71a8b  $original" | sha256sum --status -c -
patch -s --batch --forward --fuzz=0 -o "$tmp/base.cu" "$original" <../packcache85/packcache85.patch
echo "c914770b2e6a6efa3390e9964b547279097f9ecd71a5f291d6b9290ccf465601  $tmp/base.cu" | sha256sum --status -c -
patch -s --batch --forward --fuzz=0 -o "$tmp/lease.cu" "$tmp/base.cu" <packlease88.patch
echo "c150347df57eb714d20e6a457bb15ad6f97227fec85db3ab1d0eb8a3cf098239  $tmp/lease.cu" | sha256sum --status -c -
for variant in base lease; do
    awk '
        /^struct Resident [{]/ {resident=1}
        resident {print; if (/^};/) resident=0; next}
        /^void ensure_resident\(/ {cache=0; done=1}
        !done && (/^struct Cache [{]/ || /^#if defined\(NEURO_PACKCACHE85\)/) {cache=1}
        /^struct Uploads [{]/ {upload=1}
        /^void enqueue_panel\(/ {exit}
        cache || upload {print}
    ' "$tmp/$variant.cu" >"$tmp/$variant.inc"
done
# Same synthetic inputs, independent inverse permutation and fallback checks as 85.
sed -n '/^using Bytes = /,/^void exercise() {/{ /^void exercise() {/!p; }' \
    ../packcache85/pair.cpp >"$tmp/oracle.inc"
case "${2:-base}" in
    base) ;; # unchanged 85
    off) cp "$tmp/lease.inc" "$tmp/base.inc" ;; # same helper, 88 disabled
    *) echo 'expected base or off' >&2; exit 2 ;;
esac
compile() {
    "${CXX:-c++}" -std=c++17 -O3 -Wall -Wextra -Werror -I"$tmp" -I"$src/include" \
        -I"$src/cuda" -I"${CUDA_HOME:-/usr/local/cuda}/include" pair.cpp \
        "$build/libneuro_pearl_input.a" "$build/libneuro_pearl_donor.a" \
        "$build/libneuro_blake3.a" -pthread "$@"
}
compile -DTEST_ALLOC_FAILURE -Wl,--wrap=_Znam,--wrap=_Znwm -o "$tmp/fault"
"$tmp/fault"
compile -o "$tmp/pair"
"$tmp/pair"
