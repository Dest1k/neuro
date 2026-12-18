#!/bin/bash
set -euo pipefail
umask 077
export TMPDIR="$PWD/tmp" CUDA_VISIBLE_DEVICES=
tag=$1
opts=(-O3 -DBLAKE3_USE_NEON=0 -std=gnu++17 -DNDEBUG -Wall -Wextra -Wno-unused-function -pthread -Ibase/native/include -Ibase/upstream/cppminer/include -Ibase/upstream/blake3/c -Ibase/native -Ibase/native/host)
engine=objects/miner_engine.cpp.o
if [[ $tag == before ]]; then
 g++ "${opts[@]}" -c trial.cpp -o objects/trial.o
else
 engine=objects/candidate.o
 g++ "${opts[@]}" -c candidate/native/host/miner_engine.cpp -o "$engine"
fi
libs=(); for lib in neuro_miner_engine neuro_miner_ledger neuro_pool_session neuro_pool_wire neuro_search_journal neuro_mining_job neuro_pearl_proof neuro_pearl_input neuro_pearl_donor neuro_fullk_reference; do libs+=("objects/lib$lib.a");done
g++ -O3 -DNDEBUG -Wl,--gc-sections,--wrap=read,--wrap=__read_chk,--wrap=cp_proof_build,--wrap=cp_proof_verify,--wrap=_ZN5neuro4host11MinerLedger6finishEmjNS0_14AttemptOutcomeE,--wrap=_ZN5neuro4host11MinerLedger8responseEmjmib objects/trial.o "$engine" "${libs[@]}" deps/libcp_proof_ffi.a -lgcc_s -lutil -lrt -lpthread -lm -ldl -lc objects/libneuro_compute_suspend.a objects/libneuro_blake3.a -o bin/$tag
sha256sum bin/$tag
