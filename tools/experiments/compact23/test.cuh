
int main(int argc, char** argv) {
    using namespace neuro::bt23;
    try {
        if (argc != 2) throw std::runtime_error("usage: layout_test fixture-directory");
        const auto path = std::string(argv[1]) + "/compact-bt";
        for (const auto& file : {path, path + "-next", path}) {
            const auto dense = load(file + ".raw", N * K);
            auto data = load(file + ".bin", N * R + K * 2);
            Inputs(data).check_layout(dense);
            std::printf("PASS host lane layout %s bytes=%d\n", file.c_str(), N*K);
            for (int bad = 0; bad < 3; ++bad) {
                auto copy = data;
                if (bad == 0) copy[127] = -17;
                if (bad == 1) copy[N * R + 8] = -128;
                if (bad == 2) copy[N * R] = copy[N * R + 1];
                bool caught = false;
                try { Inputs rejected(copy); } catch (const std::runtime_error&) { caught = true; }
                if (!caught) throw std::runtime_error("invalid input accepted");
            }
        }
        // Every signed pair must produce a single isolated byte.
        for (int i = -16; i <= 47; ++i)
            for (int j = -16; j <= 47; ++j)
                if (delta(std::int8_t(i), std::int8_t(j)) != unsigned((256 + i - j) % 256))
                    throw std::runtime_error("invalid difference");
        std::puts("PASS 4096 signed differences and invalid input checks");
    } catch (const std::exception& e) {
        std::fprintf(stderr, "FAIL %s\n", e.what());
        return 2;
    }
}
