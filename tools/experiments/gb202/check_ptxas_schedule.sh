#!/usr/bin/env bash
# CPU-only replay of the host loops in the historical PTXAS pair probe.
# Run from the repository root with git history, GNU coreutils and g++.
# No CUDA headers, device, model, pool or stored measurement required.
set -euo pipefail
umask 077
revision=5032c53ef82c14106ed88903d3c68584c3f8001e
sha=9d0e662190552fbf66dda60d28139dd578b10d42a258fcb8133cdb7582d81667
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
git show "$revision:native/cuda/gb202_probe.cu" > "$work/probe.cu"
cd "$work"
# The ranges below apply only to this exact file.
printf '%s  probe.cu\n' "$sha" | sha256sum --strict --check --quiet -

{
cat <<'CPP'
#include <algorithm>
#include <cassert>
#include <iostream>
#include <map>
#include <vector>

struct Event { int e = 0; };
struct Options { int pairs = 10, reps = 16; };
struct Panel { struct { int shape = 0; } spec; };

int counts[2]{}, pending = 0, timed = 0, reference = 0;
std::map<int, int> batches;

template<bool Primary>
void launch(int, int, void* = nullptr) {
    ++counts[Primary];
    ++pending;
}
void check(int status) { assert(status == 0); }
int cudaDeviceSynchronize() {
    if (pending) ++batches[pending];
    pending = 0;
    return 0;
}
int cudaEventSynchronize(int) {
    timed += pending;
    return cudaDeviceSynchronize();
}
int cudaEventRecord(int) { return 0; }
int unix_ns() { return 0; }
void make_reference(Panel&, int, int) { ++reference; }

template<bool Primary>
void verify(const Panel& panel, int inputs, void* final_c) {
    auto s = panel.spec.shape;
CPP
sed -n '281p' probe.cu
cat <<'CPP'
    assert(pending == 1);
    check(cudaDeviceSynchronize());  // model the blocking readback on line 283
}

template<bool Primary>
void visit(const Panel& panel, int inputs, Options o, int, int, int, Event begin, Event end) {
CPP
sed -n '309,316p' probe.cu
cat <<'CPP'
    (void)start_ns;
}

int main() {
    std::vector<Panel> panels(1);
    Options o;
    constexpr bool paired_ptxas = true;
    int primary = 1, secondary = 0, inputs = 0;
    struct { int p; } plain{}, out{};
    struct { void* p; } cells{&inputs};
    {
CPP
sed -n '362,367p;374,378p;381,408p' probe.cu
cat <<'CPP'
    assert(reference == 1 && counts[0] == 491 && counts[1] == 491);
    assert(pending == 0 && timed == 640 && batches.size() == 4);
    assert(batches.at(1) == 6 && batches.at(2) == 40);
    assert(batches.at(16) == 40 && batches.at(32) == 8);
    std::cout << "CPU control flow only. Reference " << reference
              << ", O1 " << counts[0] << ", O3 " << counts[1]
              << ", total " << reference + counts[0] + counts[1]
              << ", timed " << timed << '\n';
    for (auto [size, count] : batches)
        std::cout << size << " candidate launches x " << count << " groups\n";
}
CPP
} > schedule.cpp

g++ -std=c++17 -Wall -Wextra -Werror -pedantic -o schedule schedule.cpp
./schedule
