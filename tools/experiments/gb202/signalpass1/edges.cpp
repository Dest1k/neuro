// SPDX-License-Identifier: MIT
// Test-only checks for single byte changes to an otherwise untouched compact input.
#include "neuro/pearl_proof.hpp"
#include "fixtures/pearl_golden.hpp"
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>
#include <cstdint>

int main() try {
    using namespace neuro;
    constexpr std::size_t block = 256 * 1024;
    constexpr std::size_t length = 1536 * fullk::inner;
    static_assert(block == 64 * fullk::inner && length == 24 * block);
    const auto& f = pearl_golden::fixtures.back();
    pearl::Request r;
    r.cert_version = 3;
    r.shape = {1536,5120};
    r.header.assign(f.header.begin(),f.header.end());
    r.seed.assign(f.seed.begin(),f.seed.end());
    r.defer_a_noise = r.narrow_deferred = true;
    r.attempt_index = 0;
    const proof::Tile tile{0,0};
    auto p = pearl::prepare_zero_b(r);
    pearl::copy_cached_signal(p.signal_stamp,p.signal_attempt,p.signal_a);
    if (p.signal_a.size()!=length) throw std::runtime_error("length");
    proof::Target target{};
    target[2]=0x1f;
    target[3]=target[4]=0xff;
    const auto build=[&]{ return proof::build_deferred_plain(r,p,tile); };
    const auto gold=build();
    const auto verify=[&](const std::string& raw){
        const auto v=proof::verify_plain(r.header,raw,target,r.cert_version);
        if (!v.valid || raw!=gold) throw std::runtime_error("invalid control");
        std::cout << raw << '\n';
    };
    verify(gold);
    const auto original=p;
    int bad=0;
    const auto reject=[&](const std::string& expected) {
        try { (void)build(); }
        catch (const std::invalid_argument& e) {
            if (std::string(e.what()).find(expected)==std::string::npos) throw;
            ++bad;
            return;
        }
        throw std::runtime_error("unrejected mutation "+expected);
    };
    std::vector<std::size_t> pos{0,length-1};
    for (std::size_t i=block;i<length;i+=block) {
        pos.push_back(i-1);
        pos.push_back(i);
    }
    int outside=0;
    for (auto off:pos) {
        auto& byte=p.signal_a[off];
        const auto old=byte;
        const bool exterior=(off/fullk::inner)>=fullk::hash_rows;
        if (exterior) ++outside;
        p.mutation_rows.clear();
        p.changed_row=-1;
        // Legal int7, wrong commitment. Keep job, seeds and all other bytes intact.
        byte=old==0 ? 1 : 0;
        reject("commitments");
        p.mutation_rows={exterior ? 0 : 128};
        p.changed_row=p.mutation_rows.front();
        byte=old==64 ? -64 : 64;
        reject("commitments");
        byte=old==-64 ? 63 : -64;
        reject("commitments");
        for (int value:{-128,-65,65,127}) {
            byte=static_cast<std::int8_t>(value);
            reject("int7 range");
        }
        byte=old;
        std::cerr << "position " << off << ' ' << exterior << " 3 4\n";
    }
    if (outside!=47 || p.signal_a!=original.signal_a || bad!=336) throw std::runtime_error("positions");
    p=original;
    p.job_key[0]^=1;
    p.signal_a.back()=65;
    reject("int7 range");
    p.signal_a.back()=original.signal_a.back();
    reject("commitments");
    p=original;
    for (std::size_t n:{length-1,length+1,length-block}) {
        p.signal_a.resize(n);
        reject("dimensions");
        p.signal_a=original.signal_a;
    }
    p.signal_bt.push_back(1);
    reject("dimensions");
    p=original;
    p.commitment_a[0]^=1;
    reject("commitments");
    p=original;
    p.commitment_b[0]^=1;
    reject("commitments");
    p=original;
    p.a_noise_seed[0]^=1;
    reject("noise seeds");
    p=original;
    p.b_noise_seed[0]^=1;
    reject("noise seeds");
    p=original;
    p.noisy.shape.rows-=128;
    reject("dimensions");
    p=original;
    if (bad!=347) throw std::runtime_error("count");
    verify(build());
    std::cerr << "PASS blocks=24 boundaries=23 positions=48 outside=47 in_range=144"
              << " outside_in_range=141 invalid_range=192 extra=11 rejected=347 controls=2\n";
    return std::cout && std::cerr ? 0 : 1;
} catch(const std::exception& e) {std::cerr<<"FAIL "<<e.what()<<'\n';return 1;}
