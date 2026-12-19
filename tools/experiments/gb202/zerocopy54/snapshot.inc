// SPDX-License-Identifier: MIT
// Inside the adapter's anonymous namespace. The donor_config_mutex protects
// this single in-process snapshot. It never accepts a tree from outside.
extern "C" int neuro_zero_copy54(const std::uint8_t*, std::uint8_t*, std::size_t,
                                 std::uint8_t*);

struct ZeroSnapshot {
    Digest key{}, root{};
    std::vector<std::uint8_t> tree;
    bool valid = false;

    bool restore(PearlMatrixHash* h, std::vector<std::int8_t>& signal,
                 const Digest& job_key) {
        constexpr std::size_t raw = 1536 * 4096;
        if (!h || signal.size() != raw) return false;
        const auto size = pearl_matrix_tree_nodes(raw / digest_chunk) * sizeof(Digest);
        if (!valid || key != job_key || tree.size() != size) {
            valid = false;
            try {
                tree.resize(size);
            } catch (const std::bad_alloc&) {
                return false;
            }
            if (neuro_zero_copy54(job_key.data(), tree.data(), size, root.data()))
                return false;
            key = job_key;
            valid = true;
        }
        // from_tree replaces h even on an allocation failure. Force a full
        // rebuild on error. Root equality is a sanity check, not authentication.
        Digest restored{};
        if (pearl_matrix_hash_from_tree(h, signal.data(), raw, key.data(),
                                        tree.data(), restored.data()) || restored != root) {
            valid = false;
            pearl_matrix_hash_invalidate(h);
            return false;
        }
        return true;
    }
};
