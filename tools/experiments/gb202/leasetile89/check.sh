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
patch -s --batch --forward --fuzz=0 -o "$tmp/cache.cu" "$original" <../packcache85/packcache85.patch
echo "c914770b2e6a6efa3390e9964b547279097f9ecd71a5f291d6b9290ccf465601  $tmp/cache.cu" | sha256sum --status -c -
patch -s --batch --forward --fuzz=0 -o "$tmp/lease.cu" "$tmp/cache.cu" <../packlease88/packlease88.patch
echo "c150347df57eb714d20e6a457bb15ad6f97227fec85db3ab1d0eb8a3cf098239  $tmp/lease.cu" | sha256sum --status -c -
patch -s --batch --forward --fuzz=0 -o "$tmp/tile.cu" "$tmp/lease.cu" <leasetile89.patch
echo "e1f8cecd3a4a89222fc44777c89a6f0ee2c7cb52a63a953139dd085814ea24f5  $tmp/tile.cu" | sha256sum --status -c -
mode=${2:-base}
case "$mode" in
    base) control=lease ;; # unchanged 88
    off) control=tile ;;   # same template, 89 disabled
    triple) control=tile ;;
    *) echo 'expected base, off or triple' >&2; exit 2 ;;
esac
extract() {
    file=$1
    variant=$2
    awk '
        /^struct Resident [{]/ {resident=1}
        resident {print; if (/^};/) resident=0; next}
        /^void ensure_resident\(/ {cache=0; done=1}
        !done && (/^struct Cache [{]/ || /^#if defined\(NEURO_PACKCACHE85\)/) {cache=1}
        /^struct Uploads [{]/ {upload=1}
        /^void enqueue_panel\(/ {exit}
        cache || upload {print}
    ' "$tmp/$file.cu" >"$tmp/$variant.inc"
}
extract "$control" base
extract tile lease
# Same synthetic inputs, independent inverse permutation and fallback checks as 85.
sed -n '/^using Bytes = /,/^void exercise() {/{ /^void exercise() {/!p; }' \
    ../packcache85/pair.cpp >"$tmp/oracle.inc"
# Retain 85 and 88 on both sides. Switch only 89 in the existing test.
sed -e 's/NEURO_PACKLEASE88/NEURO_LEASETILE89/g' -e 's/packlease88_ns/leasetile89_ns/' \
    ../packlease88/pair.cpp >"$tmp/pair.cpp"
source_file="$tmp/pair.cpp"
if [ "$mode" = triple ]; then
    extract lease original
    # Retain exactly the same setup, clock boundaries and byte checks.
    sed '/^int main(/d' "$tmp/pair.cpp" >"$tmp/timing.inc"
    source_file=triple.cpp
fi
compile() {
    "${CXX:-c++}" -std=c++17 -O3 -DNEURO_PACKLEASE88=1 -Wall -Wextra -Werror -I"$tmp" -I"$src/include" \
        -I"$src/cuda" -I"${CUDA_HOME:-/usr/local/cuda}/include" "$source_file" \
        "$build/libneuro_pearl_input.a" "$build/libneuro_pearl_donor.a" \
        "$build/libneuro_blake3.a" -pthread "$@"
}
if [ "$mode" != triple ]; then
    compile -DTEST_ALLOC_FAILURE -Wl,--wrap=_Znam,--wrap=_Znwm -o "$tmp/fault"
    "$tmp/fault"
fi
compile -o "$tmp/pair"
"$tmp/pair"
