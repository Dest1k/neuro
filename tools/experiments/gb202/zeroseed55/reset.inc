// SPDX-License-Identifier: MIT
// Called under donor_config_mutex, after clearing all changed rows, with
// invalid state and stamp. No partially updated sequence can be resumed.
extern "C" int neuro_zero_seed55(const PearlMatrixHash*, const std::int8_t*,
                                 const std::uint8_t*, std::uint8_t*, std::size_t,
                                 std::uint8_t*);

void finish_zero(SignalCommitment& cache, const std::vector<std::uint64_t>& dirty,
                 const std::function<void()>& control = {}) {
    auto& seed = cache.zero;
    if (control) control();
    if (seed.valid && seed.key == cache.job_key) {
        seed.valid = false;
        Digest root{};
        if (!pearl_matrix_hash_from_tree(cache.hash, cache.signal.data(), cache.signal.size(),
                                         cache.job_key.data(), seed.tree.data(), root.data()) &&
            root == seed.root) {
            if (control) control();
            cache.commitment = root;
            seed.valid = true;
            return;
        }
        // Import replaces the donor's levels even on failure. Rebuild from
        // real bytes, never reuse any part of the unsuccessful import.
        pearl_matrix_hash_invalidate(cache.hash);
    }
    seed.valid = false;
    digest_signal(cache, cache.job_key, dirty.data(), dirty.size(), false, control);
    if (control) control();
    if (!cache.hash) return;
    if (!neuro_zero_seed55(cache.hash, cache.signal.data(), cache.job_key.data(),
                           seed.tree.data(), seed.tree.size(), seed.root.data()) &&
        seed.root == cache.commitment) {
        if (control) control();
        seed.key = cache.job_key;
        seed.valid = true;
    }
}
