#!/bin/sh
# Linux, CUDA toolchain. Build the actual binaries but run only the offline test doubles.
set -eu
cd "$(dirname "$0")/../../../.."
p=tools/experiments/gb202/rowengine52
src=tools/experiments/gb202/rowcall53
pend="$src/../rowpend48"
b=build/rowcall53
nv=${CUDA_HOME:-/usr/local/cuda}
. "$p/build.sh"
patch --batch --fuzz=0 -o "$b/neuro_miner.cpp" native/host/neuro_miner.cpp <"$src/call.patch"
patch --batch --fuzz=0 -o "$b/mining_cuda.cu" native/cuda/mining_cuda.cu <"$pend/pending.patch"
compile_engine -c native/host/miner_console.cpp -o "$b/console.o"
compile_engine -c native/host/miner_telemetry.cpp -o "$b/telemetry.o"
compile_cli() {
    compile_engine -DNEURO_MINER_CUDA=1 -DNEURO_EXPERIMENTAL_PROOF_WORKER=1 \
        -DNEURO_PININDEX44=1 -DNEURO_ROWPEND48=1 -I "$pend" "$@" -c "$b/neuro_miner.cpp"
}
for required in NEURO_MINER_CUDA NEURO_ROWUSE47 NEURO_PININDEX44 NEURO_ROWPEND48; do
    if compile_cli -DNEURO_ROWCALL53=1 "-U$required" -E -o /dev/null 2>"$b/$required.log"; then
        echo "Missing dependency accepted: $required" >&2
        exit 1
    fi
    grep -q 'NEURO_ROWCALL53 requires' "$b/$required.log"
done
compile_cli -o "$b/control.o"
compile_cli -DNEURO_ROWCALL53=1 -o "$b/forecast.o"
compile_cuda() {
    "$nv/bin/nvcc" -ccbin "${CUDAHOSTCXX:-$cxx}" -std=c++17 -O3 -DNDEBUG -arch=sm_120 \
        -I "$b" -I native/include -I native/cuda "$@"
}
compile_cuda -DNEURO_PININDEX44=1 -DNEURO_ROWPEND48=1 --pre-include "$pend/pending.hpp" \
    -c "$b/mining_cuda.cu" -o "$b/mining_cuda.o"
for name in fullk_kernel noise_fuse jackpot; do
    compile_cuda -c "native/cuda/$name.cu" -o "$b/$name.o"
done
set -- "$b/console.o" "$b/telemetry.o" "$b/mining_cuda.o" "$@" -L"$nv/lib64" -lcudart_static
for variant in control forecast; do
    compile_engine "$b/$variant.o" "$b/fullk_kernel.o" "$b/noise_fuse.o" "$b/jackpot.o" "$@" \
        -o "$b/$variant"
done

# A second link replaces kernel launches, runtime calls and the synthetic index
# transfer. Keep both CLI objects identical to those in the real links above.
for name in GetDeviceCount DeviceGetPCIBusId DeviceReset StreamQuery StreamDestroy \
            SetDevice GetDeviceProperties StreamCreateWithFlags Malloc Free MallocHost FreeHost \
            MemsetAsync MemcpyAsync StreamSynchronize Memcpy2DAsync EventCreate EventRecord \
            EventDestroy EventElapsedTime; do
    set -- "$@" "-Wl,--wrap=cuda$name"
done
compile_engine -DNEURO_PININDEX44=1 -DNEURO_ROWPEND48=1 -I native/cuda -I "$nv/include" \
    -c "$src/host.cpp" -o "$b/host.o"
for variant in control forecast; do
    compile_engine "$b/$variant.o" "$b/host.o" "$@" -Wl,--wrap=pearl_fill_random_a_row \
        -Wl,--wrap=main -o "$b/$variant-offline"
done
timeout 75s python3 -IB "$src/check.py" "$b"
