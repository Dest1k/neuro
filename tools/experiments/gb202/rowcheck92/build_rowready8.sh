#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Standalone offline executable only. No driver query or execution.
set -euo pipefail
umask 077
export CUDA_VISIBLE_DEVICES="" LC_ALL=C
src=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$src/../../../.." && pwd)
nv=$(cd "${CUDA_HOME:?set CUDA_HOME to the CUDA 13 toolkit}" && pwd)
cxx=${CXX:?set CXX to the target compiler wrapper}
out=${1:?supply a new output directory}
mkdir -- "$out"
cd "$out"
for file in cuda/noise_fuse.cu cuda/noise_fuse.cuh cuda/mining_cuda.cu include/neuro/mining_cuda.hpp host/neuro_miner.cpp; do
    mkdir -p "native/$(dirname "$file")"
    cp "$root/native/$file" "native/$file"
done
patch --batch --forward --fuzz=0 -s -p1 < "$src/../rowarg91/rowarg91.patch"
flags=(-std=c++17 -O3 -DNDEBUG -DNEURO_ROWARG91=1 -Inative/cuda -I"$root/native/include" -I"$root/native/cuda")
for unit in rowready8 rowcheck92; do
    "$cxx" "${flags[@]}" -Wall -Wextra -Werror -I"$nv/include" -c "$src/$unit.cpp" -o "$unit.o"
done
"$nv/bin/nvcc" -ccbin="$cxx" "${flags[@]}" -gencode arch=compute_120,code=sm_120 \
    -c native/cuda/noise_fuse.cu -o noise_fuse.o
"$cxx" -Wl,--no-undefined,-Map=link.map rowready8.o rowcheck92.o noise_fuse.o \
    "$nv/lib64/libcudart_static.a" -lrt -pthread -ldl -o rowready8
# Linker's inputs, native image and required entry points. Never invoke rowready8.
nm -C --defined-only rowready8 > symbols.txt
"$nv/bin/cuobjdump" --list-elf rowready8 > images.txt
readelf -WhldV rowready8 > elf.txt
test "$(awk '/^LOAD .*\.o$/ && $2 !~ /\// {print $2}' link.map)" = $'rowready8.o\nrowcheck92.o\nnoise_fuse.o'
! grep -Eq 'host_check|neuro_miner|__wrap_cuda' link.map || exit 1
for name in 'main$' 'check_rowarg92\(' 'launch_fuse_noisy_a\(' 'launch_fuse_noisy_a_rowarg\('; do
    test "$(grep -Ec " T $name" symbols.txt)" = 1
done
test "$(wc -l < images.txt)" = 1
grep -E '^ELF file +[0-9]+: .*\.sm_120\.cubin$' images.txt
if grep -Eq 'RPATH|RUNPATH|NEEDED.*(libcuda|libcudart)' elf.txt; then exit 1; fi
sha256sum rowready8 rowready8.o rowcheck92.o noise_fuse.o native/cuda/noise_fuse.cu{,h} > SHA256SUMS
cat SHA256SUMS
