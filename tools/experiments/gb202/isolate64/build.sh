#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
[[ $(id -u) != 0 && ! -L checked ]]
mkdir -p logs tmp images
compile_guest_fixture() { gcc -static -O2 -Wall -Wextra -Werror "$@"; }
compile_guest_fixture -std=c11 tcp_residue.c -o tcp_residue
compile_guest_fixture src/supervise.c -o checked/supervisor-plus
compile_guest_fixture -DDIRECTION=-1 src/supervise.c -o checked/supervisor-minus
compile_guest_fixture checked/probe.c -o checked/control
compile_guest_fixture -DNANO_FIXTURE checked/probe.c -o checked/reference
compile_guest_fixture -DINVALIDATE -DFLAGS_ONLY checked/probe.c -o checked/flags
compile_guest_fixture -DINVALIDATE checked/probe.c -o checked/invalid
compile_guest_fixture -DINVALIDATE -DNANO_FIXTURE checked/probe.c -o checked/nano
compile_guest_fixture -DINVALIDATE -DNANO_FIXTURE -DRECOVER_NANO checked/probe.c -o checked/recover
compile_guest_fixture -DFAKE -DRECOVER_NANO checked/probe.c -o checked/fake
./checked/fake
