// SPDX-License-Identifier: MIT
void check_stage(const std::filesystem::path& root) {
    if (!std::filesystem::exists(root))
        std::filesystem::create_directories(root);
    require(std::filesystem::is_directory(root) && std::filesystem::is_empty(root),
            "stage test directory must be a new private directory");

    // Unsupported snapshots must skip staging before any publication.
    {
        const auto path = root / "unsupported";
        State state;
        state.next_id = 2;
        state.open.emplace_back().id = 1;
        state.jobs.emplace_back().next_series = 1;
        require(!forecast(state, path, 2), "missing group staged");
        state.open.push_back(state.open.front());
        require(!forecast(state, path, 1), "duplicate group staged");
        state.open.pop_back();
        state.jobs.push_back(state.jobs.front());
        require(!forecast(state, path, 1), "duplicate counter staged");
        state.jobs.pop_back();
        state.pages.emplace(0, PageRef{});
        require(!forecast(state, path, 1), "archived state staged");
        state.pages.clear();
        state.next_id = std::numeric_limits<std::uint64_t>::max();
        require(!forecast(state, path, 1), "exhausted series counter staged");
        state.next_id = 2;
        state.jobs.front().next_series = 2;
        require(!forecast(state, path, 1), "out-of-range job counter staged");
        state.jobs.clear();
        require(!forecast(state, path, 1), "missing counter staged");
    }

    const auto staged_path = [](const std::filesystem::path& target) {
        auto path = target;
        path += ".stage18";
        return path;
    };
    const auto rejects = [&](const auto& action, const char* message) {
        bool rejected = false;
        try {
            action();
        } catch (...) {
            rejected = true;
        }
        require(rejected, message);
    };

    const std::vector<std::uint8_t> old_bytes{1, 2, 3, 4};
    const std::vector<std::uint8_t> new_bytes{5, 6, 7, 8};

    {
        const auto target = root / "replace.bin";
        write_new_file(target, old_bytes.data(), old_bytes.size());
        {
            StageFile file(target, new_bytes);
            require(read_file(target) == old_bytes, "replace published before publish");
            require(file.publish(new_bytes), "matching publish failed");
            require(read_file(target) == new_bytes, "matching publish did not replace target");
            require(!std::filesystem::exists(staged_path(target)), "staging remains after publish");
            rejects([&] { (void)file.publish(new_bytes); }, "second publish accepted");
            require(read_file(target) == new_bytes, "rejected second publish changed target");
        }
        require(read_file(target) == new_bytes, "destruction after publish changed target");
        require(!std::filesystem::exists(staged_path(target)), "staging remains after publish destruction");
    }

    {
        const auto target = root / "discard.bin";
        write_new_file(target, old_bytes.data(), old_bytes.size());
        {
            StageFile file(target, new_bytes);
            require(read_file(target) == old_bytes, "discard published before discard");
            file.discard();
            require(read_file(target) == old_bytes, "discard changed target");
            require(!std::filesystem::exists(staged_path(target)), "staging remains after discard");
            rejects([&] { file.discard(); }, "second discard accepted");
        }
        require(read_file(target) == old_bytes, "destruction after discard changed target");
        require(!std::filesystem::exists(staged_path(target)), "staging remains after discard destruction");
    }

    {
        const auto target = root / "destroy.bin";
        write_new_file(target, old_bytes.data(), old_bytes.size());
        {
            StageFile file(target, new_bytes);
            require(read_file(target) == old_bytes, "destruction path published before destruction");
        }
        require(read_file(target) == old_bytes, "destruction without publish changed target");
        require(!std::filesystem::exists(staged_path(target)), "staging remains after destruction");
    }

    {
        const auto target = root / "mismatch.bin";
        const std::vector<std::uint8_t> written{10, 20, 30, 40};
        const std::vector<std::uint8_t> actual{10, 20, 30, 41};
        write_new_file(target, old_bytes.data(), old_bytes.size());
        {
            StageFile file(target, written);
            require(read_file(target) == old_bytes, "mismatch published before publish");
            require(!file.publish(actual), "last-byte mismatch was accepted");
            require(read_file(target) == old_bytes, "mismatch replaced target");
            require(!std::filesystem::exists(staged_path(target)), "staging remains after mismatch");
            rejects([&] { (void)file.publish(actual); }, "second publish after mismatch accepted");
        }
        require(read_file(target) == old_bytes, "destruction after mismatch changed target");
        require(!std::filesystem::exists(staged_path(target)), "staging remains after mismatch destruction");
    }

    {
        const auto missing_parent = root / "missing";
        const auto target = missing_parent / "failed.bin";
        require(!std::filesystem::exists(missing_parent), "missing-parent fixture already exists");
        {
            StageFile file(target, new_bytes);
            bool failed = false;
            try {
                (void)file.publish(new_bytes);
            } catch (...) {
                failed = true;
            }
            require(failed, "temporary write failure did not propagate");
            require(!std::filesystem::exists(target), "failed target exists");
            require(!std::filesystem::exists(staged_path(target)), "staging remains after write failure");
            rejects([&] { (void)file.publish(new_bytes); }, "second publish after write failure accepted");
            rejects([&] { file.discard(); }, "discard after write failure accepted");
        }
        require(!std::filesystem::exists(missing_parent), "failed writer created its missing parent");
        require(!std::filesystem::exists(staged_path(target)), "staging remains after failure destruction");
    }

    {
        const auto target = root / "sequence.bin";
        const std::vector<std::uint8_t> first_bytes{11, 12, 13, 14};
        const std::vector<std::uint8_t> second_bytes{21, 22, 23, 24};
        write_new_file(target, old_bytes.data(), old_bytes.size());
        auto previous = std::make_unique<StageFile>(target, first_bytes);
        require(read_file(target) == old_bytes, "first sequential publish happened early");
        require(previous->publish(first_bytes), "first sequential publish failed");
        require(read_file(target) == first_bytes, "first sequential publication missing");
        {
            StageFile current(target, second_bytes);
            require(read_file(target) == first_bytes, "second sequential publish happened early");
            current.wait_for_test();
            previous.reset();
            require(read_file(staged_path(target)) == second_bytes, "old owner removed new stage");
            require(current.publish(second_bytes), "second sequential publish failed");
            require(read_file(target) == second_bytes, "destroying used first object changed target");
            require(!std::filesystem::exists(staged_path(target)),
                    "staging remains after destroying used first object");
        }
        require(read_file(target) == second_bytes, "destroying second object changed target");
        require(!std::filesystem::exists(staged_path(target)), "staging remains after sequential publications");
    }
}
