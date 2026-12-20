#!/bin/sh
set -eu
if [ "$#" -lt 3 ] || [ "$#" -gt 4 ]; then
    echo "usage: sh tools/experiments/gb202/rowswap90/run.sh UPSTREAM_DIR LIB_DIR PROOF_LIB [BUILD_DIR]" >&2
    exit 2
fi
src=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root=$(CDPATH= cd -- "$src/../../../.." && pwd)
deps=$1
libs=$2
proof=$3
build=${4:-"$root/build/rowswap90"}
expected=ec83365439f9e08a39e0af9d3e322833836a2ff46b3c411a92eabe388754faed
printf '%s  %s\n' "$expected" "$proof" | sha256sum --status -c - || {
    echo 'unexpected proof archive SHA-256' >&2
    exit 1
}
mkdir -p "$build"
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/native/include/neuro" "$tmp/native/host"
cp "$root/native/include/neuro/mining_job.hpp" "$tmp/native/include/neuro/"
cp "$root/native/host/mining_job.cpp" "$tmp/native/host/"
job="$tmp/native/host/mining_job.cpp"
compile() {
    c++ -std=c++17 -O2 -Wall -Wextra -Werror -Wno-missing-field-initializers -pthread \
        -I"$tmp/native/include" -I"$tmp" -I"$root/native/include" -I"$root/native" \
        -I"$root/native/host" -I"$deps/cppminer/include" -I"$deps/blake3/c" "$@"
}
link_test() {
    compile "$@" -Wl,--start-group \
        "$libs/libneuro_pearl_input.a" "$libs/libneuro_pearl_proof.a" \
        "$libs/libneuro_pearl_donor.a" "$libs/libneuro_fullk_reference.a" \
        "$libs/libneuro_blake3.a" "$libs/libneuro_compute_suspend.a" \
        "$proof" -Wl,--end-group -lgcc_s -lutil -lrt -lm -ldl -lc
}
check() {
    name=$1
    shift
    # Observe the actual vector before transfer, during admission, after compute and on exit.
    sed -e '/if (!step(Stage::after_prepare)/a\        ::Watch watch(prepared);' \
        -e '/std::optional<ComputeLease> admission;/i\        watch.panel(arithmetic_input);' \
        -e '/if (!step(Stage::after_compute)/i\        watch.restored();' "$job" > "$tmp/observed.cpp"
    link_test "$@" "$src/check.cpp" -o "$build/$name"
    printf '%s ' "$name"
    timeout 45s "$build/$name"
}
check stock
link_test "$job" "$src/path.cpp" -o "$build/path-copy"
patch --batch --forward --fuzz=0 -s -d "$tmp" -p1 <"$src/rowswap90.patch"
(cd "$tmp/native" && sha256sum --status -c - <<'HASH'
d8762fba996ab803ece37cfb0ad94a296330435dc5b538488040b06f8b3d4925  host/mining_job.cpp
2fb2e2512cb7e828a71d1445de88f71afd284ec072cf61578903f78bfcf5bbdf  include/neuro/mining_job.hpp
HASH
)
check absent
check off -DNEURO_ROWSWAP90=0
check on -DNEURO_ROWSWAP90=1
cmp "$build/absent" "$build/off"
link_test -DNEURO_ROWSWAP90=1 "$job" "$src/path.cpp" -o "$build/path-swap"
for flag in 01 2 -1 true typo '(1)' '1+0' ''; do
    if compile "-DNEURO_ROWSWAP90=$flag" -fsyntax-only "$job" >"$tmp/error" 2>&1; then
        echo "accepted invalid flag [$flag]" >&2
        exit 1
    fi
    grep -q 'NEURO_ROWSWAP90' "$tmp/error" || { cat "$tmp/error" >&2; exit 1; }
done
link_test -DNEURO_ROWSWAP90=1 "$src/compare.cpp" -o "$build/compare"
timeout 45s "$build/compare" > "$build/pairs.csv"
{
    echo 'first,copy_ns,swap_ns'
    i=0
    while [ "$i" -lt 24 ]; do
        if [ $((i % 2)) -eq 0 ]; then
            first=copy
            a=$(timeout 15s "$build/path-copy")
            b=$(timeout 15s "$build/path-swap")
        else
            first=swap
            b=$(timeout 15s "$build/path-swap")
            a=$(timeout 15s "$build/path-copy")
        fi
        printf '%s,%s,%s\n' "$first" "$a" "$b"
        i=$((i + 1))
    done
} >"$build/path.csv"
