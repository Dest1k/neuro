#!/bin/bash
set -euo pipefail
umask 077
export TMPDIR="$PWD/tmp" CARGO_NET_OFFLINE=true PYTHONDONTWRITEBYTECODE=1 CUDA_VISIBLE_DEVICES=
ulimit -c 0
test ! -e bin
printf '%s\n' \
 'b35d64f096ac885d2aa3a75f9893440813f11f0a0f977dc6c0db4d3f4940f7f9  base/native/host/miner_engine.cpp' \
 'f30e6b5d621634c2302bd88e2799f156848b1f83c78de3aeeb33740c99551da9  fixture.hpp' \
 '963821e70e06443b1cb65e01bbdfe9e3bc9f4939e5f499005b7602b22f92b2dd  isolate.py' > checks/inputs.sha256
sha256sum --strict -c checks/inputs.sha256 REFERENCES.sha256
(cd base; sha256sum --strict --quiet -c ../BASE-SHA256SUMS)
test "$(head -1 COMMIT)" = 0eed8edad6257e8b9756b9db17d8af64ef5e4cd8
test "$(sed -n 2p COMMIT)" = 394f5c61a0f1735faf40b50b1a5d5e514112a784
mkdir bin objects
{ date --iso-8601=s; uname -smr; grep -m1 'model name' /proc/cpuinfo; python3 --version; cmake --version; g++ --version; } > checks/environment.txt
cp -R base tmp/ref
cmake -S tmp/ref -B tmp/ref/build/cpu -DCMAKE_BUILD_TYPE=Release -DNEURO_ENABLE_PROOF=ON \
 -DNEURO_ENABLE_CUDA=OFF -DNEURO_BUILD_CPU_CHECKS=ON -DNEURO_COMPACT_WITNESS=OFF -DNEURO_PIPE_WAKE=OFF \
 -DNEURO_PROOF_LIBRARY="$PWD/deps/libcp_proof_ffi.a" -DNEURO_PROOF_BUILD_REPORT="$PWD/deps/proof-build.json" >checks/cmake.log 2>&1 || { tail -30 checks/cmake.log; exit 1; }
timeout 240s cmake --build tmp/ref/build/cpu -j 4 --target neuro_miner_engine >checks/compile.log 2>&1 || { tail -30 checks/compile.log; exit 1; }
tail -4 checks/compile.log
grep -E 'NEURO_ENABLE_(CUDA|PROOF)|NEURO_COMPACT_WITNESS|NEURO_PIPE_WAKE:|CMAKE_BUILD_TYPE:' tmp/ref/build/cpu/CMakeCache.txt >checks/options.txt
cp tmp/ref/build/cpu/CMakeFiles/neuro_miner_engine.dir/native/host/{miner_engine,inference_gate}.cpp.o objects/
cp tmp/ref/build/cpu/lib*.a objects/
sha256sum objects/* > checks/shared.sha256
cat tmp/ref/build/cpu/CMakeFiles/neuro_miner_engine.dir/flags.make > checks/flags.txt
cat checks/options.txt checks/flags.txt
(cd base; sha256sum --strict --quiet -c ../BASE-SHA256SUMS)
