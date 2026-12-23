#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# From the project root. Build only. No device discovery or execution.
set -euo pipefail
export CUDA_VISIBLE_DEVICES="" RAYON_NUM_THREADS=2
dir=tools/experiments/gb202/burst137
args=(-DCMAKE_BUILD_TYPE=Release -DCMAKE_SKIP_RPATH=ON -DNEURO_ENABLE_PROOF=ON
      "-DCMAKE_PROJECT_INCLUDE=$PWD/$dir/probe.cmake")
mode=$1
case "$mode" in
  cancel-host|cancel-gpu) mode=cut-${mode#cancel-}; args+=(-DNEURO_CANCEL141=ON) ;;
esac
case "$mode" in
  cut-host|cut-gpu) probe=cut138; args+=(-DNEURO_CUT138=ON) ;;
  host|gpu) probe=burst137; args+=(-DNEURO_CUT138=OFF) ;;
  *) exit 2 ;;
esac
case "${mode#cut-}" in
  host)
    args+=(-DNEURO_ENABLE_CUDA=OFF)
    targets=("${probe}_host")
    ;;
  gpu)
    nv="${SYSROOT:?}/usr/local/cuda-13.0"
    lib="$SYSROOT/usr/lib/x86_64-linux-gnu"
    export PATH="$nv/bin:$PATH"
    args+=(-DNEURO_ENABLE_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=120-real
           -DCMAKE_CUDA_RUNTIME_LIBRARY=Static "-DCMAKE_C_COMPILER=${CC:?}"
           "-DCMAKE_CXX_COMPILER=${CXX:?}" "-DCMAKE_CUDA_HOST_COMPILER=$CXX"
           "-DCMAKE_CUDA_COMPILER=$nv/bin/nvcc" "-DOPENSSL_ROOT_DIR=$SYSROOT/usr"
           "-DOPENSSL_INCLUDE_DIR=$SYSROOT/usr/include" "-DOPENSSL_SSL_LIBRARY=$lib/libssl.so"
           "-DOPENSSL_CRYPTO_LIBRARY=$lib/libcrypto.so")
    targets=("$probe")
    ;;
  *) exit 2 ;;
esac
test ! -e "$2"
cmake -S . -B "$2" "${args[@]}"
cmake --build "$2" --parallel 3 --target "${targets[@]}"
