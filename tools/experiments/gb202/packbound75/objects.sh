#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Rebuild only the isolated full-K archives on Linux with CUDA 13.0.88.
set -euo pipefail
export CUDA_VISIBLE_DEVICES=""
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../../.." && pwd)
out=${1:?supply a new output directory}
cxx=${CXX:-g++}
cuda=${CUDA_HOME:-$(dirname "$(dirname "$(command -v nvcc)")")}
export PATH="$cuda/bin:$PATH"
nvcc --version | grep -q 'V13.0.88'
mkdir -m 700 -- "$out"
cd "$out"
cp "$root"/native/cuda/{fullk_kernel.cu,fullk_pipeline.cuh,fullk_lane.cuh} .
patch --batch --fuzz=0 -p3 <"$here/packbound75.patch"
for mode in 0 1; do
    mkdir "$mode"
    (cd "$mode"
     nvcc -ccbin="$cxx" -I"$root/native/include" -O3 -DNDEBUG -std=c++17 \
         '--generate-code=arch=compute_120,code=[sm_120]' -Xptxas=-v,-O3 \
         -DNEURO_PACKBOUND75="$mode" -keep -c ../fullk_kernel.cu -o fullk_kernel.cu.o
     ar rcs libneuro_fullk_cuda.a fullk_kernel.cu.o)
done
mkdir x1
cp 1/fullk_kernel.cudafe1.{cpp,stub.c} x1/
(cd x1
 python3 -IBS - "$here" <<'PY'
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from check import assemble
row, _ = assemble(Path("../1/fullk_kernel.ptx").read_text(), 2, 3)
if row[2:9] != (168, 0, 0, 0, 32784, 0, 0):
    raise SystemExit(f"unexpected assembler result {row}")
PY
 fatbinary --create=fullk_kernel.fatbin -64 --cmdline="-v -O3  " \
     --cicc-cmdline="-ftz=0 -prec_div=1 -prec_sqrt=1 -fmad=1 " \
     --image3=kind=elf,sm=120,file=unit.cubin --embedded-fatbin=fullk_kernel.fatbin.c
 "$cxx" -std=c++17 -D__CUDA_ARCH__=1200 -D__CUDA_ARCH_LIST__=1200 -c -x c++ \
     -DCUDA_DOUBLE_MATH_FUNCTIONS -O3 -Wno-psabi -I"$root/native/include" \
     -I"$cuda/targets/x86_64-linux/include" -isystem "$cuda/targets/x86_64-linux/include/cccl" \
     -m64 fullk_kernel.cudafe1.cpp -o fullk_kernel.cu.o
 ar rcs libneuro_fullk_cuda.a fullk_kernel.cu.o)
python3 -IBS - "$here" <<'PY'
from pathlib import Path
import csv
import subprocess
import sys
here = Path(sys.argv[1])
sys.path.insert(0, str(here.parent))
from sections import sections
with (here / 'results.csv').open() as f:
    expected = {(r['frontend'], r['assembler']): r['sha256'] for r in csv.DictReader(f)}
for mode, bounds in [('0', ('3','3')), ('1', ('2','2')), ('x1', ('2','3'))]:
    subprocess.run(['cuobjdump', '-xelf', 'all', 'libneuro_fullk_cuda.a'], cwd=mode, check=True)
    obj, = Path(mode).glob('libneuro_fullk_cuda*.cubin')
    if sections(obj)['transcript']['sha256'] != expected[bounds]:
        raise SystemExit(f"unexpected kernel in {mode}")
PY
