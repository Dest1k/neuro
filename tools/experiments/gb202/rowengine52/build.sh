# Shared by the two isolated host builds. Sets the linker arguments for the caller.
cxx=${CXX:-c++}
export CUDA_VISIBLE_DEVICES=""
lib=${NEURO_PROOF_LIBRARY:-"$PWD/build/proof-target/x86_64-unknown-linux-gnu/release/libcp_proof_ffi.a"}
report=${NEURO_PROOF_BUILD_REPORT:-"$PWD/artifacts/proof-build.json"}
cmake -S . -B "$b" -DCMAKE_BUILD_TYPE=Release -DNEURO_ENABLE_CUDA=OFF -DNEURO_ENABLE_PROOF=ON \
    -DNEURO_PROOF_LIBRARY="$lib" -DNEURO_PROOF_BUILD_REPORT="$report"
cmake --build "$b" --target neuro_pearl_proof neuro_compute_suspend --parallel 4
mkdir -p "$b/neuro"
patch --batch --fuzz=0 -o "$b/pearl_input.cpp" native/pearl/pearl_input.cpp <"$p/../rowuse47/use.patch"
patch --batch --fuzz=0 -o "$b/neuro/mining_job.hpp" native/include/neuro/mining_job.hpp <"$p/../rowclaim51/header.patch"
patch --batch --fuzz=0 -o "$b/mining_job.cpp" native/host/mining_job.cpp <"$p/../rowclaim51/claim.patch"
compile_engine() {
    "$cxx" -std=c++17 -O2 -Wall -Wextra -Werror -Wno-missing-field-initializers -DNEURO_ROWUSE47=1 -DBLAKE3_USE_NEON=0 \
        -I "$b" -I "$p/../rowclaim51" -I native/tests -I "$p/../rowprep35" -I native/host -I native/include \
        -I native -I upstream/cppminer/include -I upstream/blake3/c "$@"
}
compile_engine -c "$b/pearl_input.cpp" -o "$b/input.o"
compile_engine -c "$b/mining_job.cpp" -o "$b/job.o"
patch --batch --fuzz=0 -o "$b/neuro/miner_engine.hpp" native/include/neuro/miner_engine.hpp <"$p/header.patch"
engine_patch="$p/engine.patch"
if [ "$b" = build/rowexit69 ]; then
    patch --batch --fuzz=0 -o "$b/engine.patch" "$engine_patch" <"$p/../rowexit69/engine-update.patch"
    engine_patch="$b/engine.patch"
fi
patch --batch --fuzz=0 -o "$b/miner_engine.cpp" native/host/miner_engine.cpp <"$engine_patch"
patch --batch --fuzz=0 -o "$b/neuro/inference_gate.hpp" native/include/neuro/inference_gate.hpp <"$p/control-header.patch"
patch --batch --fuzz=0 -o "$b/inference_gate.cpp" native/host/inference_gate.cpp <"$p/control.patch"
compile_engine -c "$b/miner_engine.cpp" -o "$b/engine.o"
compile_engine -Wno-error=sign-compare -c "$b/inference_gate.cpp" -o "$b/gate.o"
# All four include mining_job.hpp. Use the same class definition in every object.
for name in miner_ledger pool_session pool_wire search_journal; do
    compile_engine -c "native/host/$name.cpp" -o "$b/$name.o"
done
set -- "$b/engine.o" "$b/gate.o" "$b/miner_ledger.o" "$b/pool_session.o" "$b/pool_wire.o" \
    "$b/search_journal.o" "$b/job.o" -L"$b" -lneuro_pearl_proof "$b/input.o" -lneuro_pearl_donor \
    -lneuro_fullk_reference "$lib" -lneuro_compute_suspend -lneuro_blake3 -Wl,--gc-sections -lutil -lrt -pthread -lm -ldl
