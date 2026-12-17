void run(const std::string& directory, int device, int launches, int cycles) {
    CK23(cudaSetDevice(device));
    cudaDeviceProp gpu{};
    CK23(cudaGetDeviceProperties(&gpu, device));
    if (gpu.major != 12 || gpu.minor != 0 || gpu.warpSize != 32)
        throw std::runtime_error("SM120 with 32-thread warps required");
    std::printf("bt23 device=%d sm=%d gpu=%s launches_per_visit=%d cycles=%d\n",
                device, gpu.multiProcessorCount, gpu.name, launches, cycles);
    std::puts("mode=0 packed_control mode=1 signed_basis mode=2 audit_only");
    attributes(0, fullk_kernel_lane<128,128,1,false,2,true>);
    attributes(1, bt23_kernel<false>);
    attributes(2, bt23_kernel<true>);

    Device<std::int8_t> a(rows * inner), b(cols * inner);
    Device<bt23::Four> u(cols * rank / 4);
    Device<bt23::Select> pairs(inner / 4);
    Device<std::uint32_t> h(words), recovered(cols * inner / 4);
    Device<std::int32_t> c(cells);
    bt23::Bytes dense_a(rows * inner), got_bt(cols * inner);
    std::vector<std::uint32_t> ref_h(words), got_h(words);
    std::vector<std::int32_t> ref_c(cells), got_c(cells);
    const auto one = [&](int mode, std::int32_t* out) {
        switch (mode) {
        case 0:
            fullk_kernel_lane<128,128,1,false,2,true><<<dim3(80,6),128>>>(a.p,b.p,h.p,out,field);
            break;
        case 1:
            bt23_kernel<false><<<dim3(80,6),128>>>(a.p,u.p,pairs.p,h.p,out,nullptr);
            break;
        case 2:
            bt23_kernel<true><<<dim3(80,6),128>>>(a.p,u.p,pairs.p,h.p,out,recovered.p);
            break;
        default: throw std::runtime_error("unknown mode");
        }
    };
    constexpr int bt_bytes = cols * inner;
    const auto root = directory + "/compact-bt";
    const auto h0 = bt23::load(root + ".raw", bt_bytes);
    const auto h1 = bt23::load(root + "-next.raw", bt_bytes);
    if (h0 == h1) throw std::runtime_error("expected different Bt for H1");
    const char* labels[] = {"H0-zero", "H0-extrema", "H1-signed8", "H0-reload-noise"};
    for (int pattern = 0; pattern < 4; ++pattern) {
        const auto& bt = pattern == 2 ? h1 : h0;
        const auto data = bt23::load(root + (pattern == 2 ? "-next.bin" : ".bin"),
                                     cols * rank + inner * 2);
        const auto before = now_ns();
        const bt23::Inputs input(data);
        const auto after = now_ns();
        input.check_layout(bt);
        std::uint32_t seed = 131u + pattern;
        auto next = [&] { seed = seed * 1664525u + 1013904223u; return seed; };
        for (auto& x : dense_a) {
            if (pattern == 0) x = 0;
            else if (pattern == 1) x = next() >> 31 ? -128 : 127;
            else if (pattern == 2) x = std::int8_t(int(next() >> 24) - 128);
            else {
                const int y = int(next() >> 26);
                x = std::int8_t(y - int(next() >> 26));
            }
        }
        CK23(cudaMemcpy(a.p, dense_a.data(), dense_a.size(), cudaMemcpyHostToDevice));
        CK23(cudaMemcpy(b.p, bt.data(), bt.size(), cudaMemcpyHostToDevice));
        CK23(cudaMemset(h.p, 0x3c, words * sizeof(*h.p)));
        CK23(cudaMemset(c.p, 0xc3, cells * sizeof(*c.p)));
        CK23(launch_fullk(a.p, b.p, h.p, c.p, field));
        CK23(cudaMemcpy(ref_h.data(), h.p, words * sizeof(*h.p), cudaMemcpyDeviceToHost));
        CK23(cudaMemcpy(ref_c.data(), c.p, cells * sizeof(*c.p), cudaMemcpyDeviceToHost));
        spot(dense_a.data(), bt.data(), ref_h.data(), ref_c.data());
        pack(a.p, dense_a.data(), rows, true);
        pack(b.p, bt.data(), cols, false);
        const auto upload = now_ns();
        CK23(cudaMemcpy(u.p, input.basis.data(), input.basis.size() * sizeof(*u.p), cudaMemcpyHostToDevice));
        CK23(cudaMemcpy(pairs.p, input.sel.data(), input.sel.size() * sizeof(*pairs.p), cudaMemcpyHostToDevice));
        CK23(cudaStreamSynchronize(nullptr));
        const auto ready = now_ns();
        for (const int mode : {0, 2, 1}) {
            for (const bool keep : {true, false}) {
                CK23(cudaMemset(h.p, keep ? 0x5a : 0xa5, words * sizeof(*h.p)));
                if (keep) CK23(cudaMemset(c.p, 0x5a, cells * sizeof(*c.p)));
                if (mode == 2) CK23(cudaMemset(recovered.p, 0x80, bt_bytes));
                one(mode, keep ? c.p : nullptr);
                CK23(cudaGetLastError());
                if (mode == 2) {
                    CK23(cudaMemcpy(got_bt.data(), recovered.p, bt_bytes, cudaMemcpyDeviceToHost));
                    compare(bt.data(), got_bt.data(), bt_bytes, mode, "reconstructed_Bt");
                }
                CK23(cudaMemcpy(got_h.data(), h.p, words * sizeof(*h.p), cudaMemcpyDeviceToHost));
                compare(ref_h.data(), got_h.data(), words, mode, keep ? "words_with_C" : "words_only");
                if (keep) {
                    CK23(cudaMemcpy(got_c.data(), c.p, cells * sizeof(*c.p), cudaMemcpyDeviceToHost));
                    compare(ref_c.data(), got_c.data(), cells, mode, "C");
                }
            }
        }
        std::printf("exact=%s Bt=%d C=%d words=%d host_repack_us=%.3f H2D_us=%.3f status=PASS\n",
                    labels[pattern], bt_bytes, cells, words, (after-before)/1e3, (ready-upload)/1e3);
        std::fflush(stdout);
    }

    // One warm cycle and four symmetric ABBA + BAAB intervals on resident H0.
    // Time only the multiply+transcript path without C or audit writes.
    constexpr int order[] = {0,1,1,0,1,0,0,1};
    Event start, end;
    std::puts("visit interval cycle slot mode host_begin_ns host_end_ns gpu_ms");
    for (int interval = -1; interval < 4; ++interval) {
        const int count = interval < 0 ? 1 : cycles;
        double total[2]{};
        for (int cycle = 0; cycle < count; ++cycle) {
            for (int slot = 0; slot < 8; ++slot) {
                const int mode = order[slot];
                const auto begin = now_ns();
                CK23(cudaEventRecord(start.e));
                for (int i = 0; i < launches; ++i) one(mode, nullptr);
                CK23(cudaGetLastError());
                CK23(cudaEventRecord(end.e));
                CK23(cudaEventSynchronize(end.e));
                const auto finish = now_ns();
                float ms = 0;
                CK23(cudaEventElapsedTime(&ms, start.e, end.e));
                if (!(ms > 0) || !std::isfinite(ms)) throw std::runtime_error("invalid CUDA timer");
                total[mode] += ms;
                if (interval >= 0)
                    std::printf("visit %d %d %d %d %lld %lld %.7f\n",
                                interval, cycle, slot, mode, begin, finish, double(ms));
                if (cycle + 1 == count && slot >= 6) {
                    CK23(cudaMemcpy(got_h.data(), h.p, words * sizeof(*h.p), cudaMemcpyDeviceToHost));
                    compare(ref_h.data(), got_h.data(), words, mode, "after_timing");
                }
            }
        }
        if (interval < 0) continue;
        const double n = double(count) * 4 * launches;
        for (int mode = 0; mode < 2; ++mode)
            std::printf("interval=%d mode=%d launches=%.0f us=%.6f TMAC_s=%.6f ratio=%.6f\n",
                        interval, mode, n, total[mode] * 1000 / n, macs * n / (total[mode] * 1e9),
                        total[0] / total[mode]);
        std::fflush(stdout);
    }
    std::puts("PASS bt23 kernel_only=1 mining_evidence=0");
}
} // namespace neuro::fullk::btprobe

int main(int argc, char** argv) {
    try {
        if (argc < 2 || argc > 5)
            throw std::runtime_error("usage: bt23 fixture-directory [device [launches_per_visit [cycles]]]");
        auto arg = [&](int i, int d, int lo, int hi) {
            if (i >= argc) return d;
            char* end = nullptr;
            const auto v = std::strtol(argv[i], &end, 10);
            if (end == argv[i] || *end != 0 || v < lo || v > hi) throw std::runtime_error("invalid argument");
            return int(v);
        };
        neuro::fullk::btprobe::run(argv[1], arg(2,0,0,255), arg(3,32,1,128), arg(4,2,1,8));
    } catch (const std::exception& e) {
        std::fprintf(stderr, "FAIL bt23 %s\n", e.what());
        return 2;
    }
}
