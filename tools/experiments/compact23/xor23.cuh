void run(int id, int launches, int cycles) {
    CK23(cudaSetDevice(id));
    cudaDeviceProp prop{};
    CK23(cudaGetDeviceProperties(&prop, id));
    if (prop.major != 12 || prop.minor != 0 || prop.warpSize != 32)
        throw std::runtime_error("SM120 with 32-thread warps required");
    std::printf("xor23 device=%d sm=%d gpu=%s launches_per_visit=%d cycles=%d\n",
                id, prop.multiProcessorCount, prop.name, launches, cycles);
    attributes(0, fullk_kernel_lane<128,128,1,false,2,true>);
    attributes(2, xor23_kernel<2,128,128,1,false,2,true>);
    attributes(4, xor23_kernel<4,128,128,1,false,2,true>);

    Device<std::int8_t> a(rows * inner), b(cols * inner);
    Device<std::uint32_t> h(words);
    Device<std::int32_t> c(cells);
    std::vector<std::int8_t> dense((rows + cols) * inner);
    std::vector<std::uint32_t> ref_h(words), got_h(words);
    std::vector<std::int32_t> ref_c(cells), got_c(cells);
    const auto one = [&](int mode, std::int32_t* out) {
        switch (mode) {
        case 0: fullk_kernel_lane<128,128,1,false,2,true><<<dim3(80,6),128>>>(a.p,b.p,h.p,out,field); break;
        case 2: xor23_kernel<2,128,128,1,false,2,true><<<dim3(80,6),128>>>(a.p,b.p,h.p,out,field); break;
        case 4: xor23_kernel<4,128,128,1,false,2,true><<<dim3(80,6),128>>>(a.p,b.p,h.p,out,field); break;
        default: throw std::runtime_error("unknown chain count");
        }
    };

    // The final pattern stays resident throughout timing. Its LCG matches
    // the signed inputs of the compact-pipeline microbenchmarks.
    const std::uint32_t seeds[] = {0, 0x81219u, 0x4abcdeu, 271u, 131u};
    const char* labels[] = {"zero", "extrema", "signed8", "noise271", "noise131"};
    for (int p = 0; p < 5; ++p) {
        auto seed = seeds[p];
        auto next = [&] { seed = seed * 1664525u + 1013904223u; return seed; };
        for (auto& x : dense) {
            if (p == 0) x = 0;
            else if (p == 1) x = next() >> 31 ? -128 : 127;
            else if (p == 2) x = int(next() >> 24) - 128;
            else {
                const int y = int(next() >> 26);
                x = y - int(next() >> 26);
            }
        }
        const auto* bt = dense.data() + rows * inner;
        CK23(cudaMemcpy(a.p, dense.data(), rows * inner, cudaMemcpyHostToDevice));
        CK23(cudaMemcpy(b.p, bt, cols * inner, cudaMemcpyHostToDevice));
        CK23(cudaMemset(h.p, 0x3c, words * sizeof(*h.p)));
        CK23(cudaMemset(c.p, 0xc3, cells * sizeof(*c.p)));
        CK23(launch_fullk(a.p, b.p, h.p, c.p, field));
        CK23(cudaMemcpy(ref_h.data(), h.p, words * sizeof(*h.p), cudaMemcpyDeviceToHost));
        CK23(cudaMemcpy(ref_c.data(), c.p, cells * sizeof(*c.p), cudaMemcpyDeviceToHost));
        spot(dense.data(), bt, ref_h.data(), ref_c.data());
        pack(a.p, dense.data(), rows, true);
        pack(b.p, bt, cols, false);
        for (const int mode : {0, 2, 4}) {
            for (const bool keep : {true, false}) {
                CK23(cudaMemset(h.p, keep ? 0x5a : 0xa5, words * sizeof(*h.p)));
                if (keep) CK23(cudaMemset(c.p, 0x5a, cells * sizeof(*c.p)));
                one(mode, keep ? c.p : nullptr);
                CK23(cudaGetLastError());
                CK23(cudaMemcpy(got_h.data(), h.p, words * sizeof(*h.p), cudaMemcpyDeviceToHost));
                compare(ref_h.data(), got_h.data(), words, mode, keep ? "words_with_C" : "words_only");
                if (keep) {
                    CK23(cudaMemcpy(got_c.data(), c.p, cells * sizeof(*c.p), cudaMemcpyDeviceToHost));
                    compare(ref_c.data(), got_c.data(), cells, mode, "C");
                }
            }
        }
        std::printf("exact pattern=%s seed=%u words=%d C=%d modes=0,2,4 transcript_only=PASS\n",
                    labels[p], seeds[p], words, cells);
        std::fflush(stdout);
    }

    // All six permutations per cycle. Each position occurs twice per mode
    // and each ordered transition occurs three times counting the cycle seam.
    constexpr int order[6][3] = {{0,2,4},{2,4,0},{4,0,2},{0,4,2},{4,2,0},{2,0,4}};
    Event start, end;
    std::printf("visit interval cycle order slot chains host_start_ns host_end_ns gpu_ms\n");
    for (int interval = -1; interval < 4; ++interval) {
        const int count = interval < 0 ? 1 : cycles;
        double total[3]{};
        for (int cycle = 0; cycle < count; ++cycle) {
            for (int i = 0; i < 6; ++i) {
                for (int slot = 0; slot < 3; ++slot) {
                    const int mode = order[i][slot];
                    const auto begin = now_ns();
                    CK23(cudaEventRecord(start.e));
                    for (int j = 0; j < launches; ++j) one(mode, nullptr);
                    CK23(cudaGetLastError());
                    CK23(cudaEventRecord(end.e));
                    CK23(cudaEventSynchronize(end.e));
                    const auto finish = now_ns();
                    float ms = 0;
                    CK23(cudaEventElapsedTime(&ms, start.e, end.e));
                    if (!(ms > 0) || !std::isfinite(ms)) throw std::runtime_error("invalid event timer");
                    total[mode / 2] += ms;
                    if (interval >= 0)
                        std::printf("visit %d %d %d %d %d %lld %lld %.7f\n",
                                    interval,cycle,i,slot,mode,begin,finish,double(ms));
                    if (cycle + 1 == count && i == 5) {
                        CK23(cudaMemcpy(got_h.data(), h.p, words * sizeof(*h.p), cudaMemcpyDeviceToHost));
                        compare(ref_h.data(), got_h.data(), words, mode, "after_timing");
                    }
                }
            }
        }
        if (interval < 0) continue;
        const double n = double(count) * 6 * launches;
        for (const int mode : {0, 2, 4}) {
            const double ms = total[mode / 2];
            std::printf("interval=%d chains=%d launches=%.0f us=%.6f TMAC_s=%.6f ratio=%.6f\n",
                        interval,mode,n,ms * 1000 / n,macs * n / (ms * 1e9),total[0] / ms);
        }
        std::fflush(stdout);
    }
    std::puts("PASS xor23 synthetic_only=1 mining_evidence=0");
}
} // namespace neuro::fullk::probe23

int main(int argc, char** argv) {
    try {
        if (argc > 4) throw std::runtime_error("usage: xor23 [device [launches_per_visit [cycles_per_interval]]]");
        auto arg = [&](int i, int d, int lo, int hi) {
            if (i >= argc) return d;
            char* end = nullptr;
            const auto v = std::strtol(argv[i], &end, 10);
            if (end == argv[i] || *end != 0 || v < lo || v > hi) throw std::runtime_error("invalid argument");
            return int(v);
        };
        neuro::fullk::probe23::run(arg(1,0,0,255), arg(2,128,1,512), arg(3,3,1,8));
    } catch (const std::exception& e) {
        std::fprintf(stderr, "FAIL xor23 %s\n", e.what());
        return 2;
    }
    return 0;
}
