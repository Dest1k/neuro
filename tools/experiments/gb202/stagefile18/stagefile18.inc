// SPDX-License-Identifier: MIT
// One owner, private fixture directory. No publication from the writer thread.
struct StageFile {
    StageFile(std::filesystem::path target, std::vector<std::uint8_t> bytes)
        : target_(std::move(target)), staging_(target_.string() + ".stage18") {
        writer_ = std::async(std::launch::async,
                             [this, path = staging_, bytes = std::move(bytes)] {
            OwnedFd marker(::open(path.c_str(), O_WRONLY | O_CLOEXEC | O_CREAT | O_EXCL, 0600));
            require(marker.fd >= 0, "cannot create staging file");
            owned_ = true;
            write_new_file(path, bytes.data(), bytes.size());
        });
    }

    ~StageFile() noexcept {
        if (writer_.valid()) writer_.wait();
        // After publication this pathname may belong to a newer writer.
        if (owned_) ::unlink(staging_.c_str());
    }

    StageFile(const StageFile&) = delete;
    StageFile& operator=(const StageFile&) = delete;
    StageFile(StageFile&&) = delete;
    StageFile& operator=(StageFile&&) = delete;

    void wait_for_test() { writer_.wait(); }

    bool publish(const std::vector<std::uint8_t>& actual) {
        consume();
        if (read_file(staging_) != actual) {
            remove_staged();
            return false;
        }
        replace_file(staging_, target_);
        owned_ = false;
        return true;
    }

    void discard() {
        consume();
        remove_staged();
    }

private:
    void consume() {
        require(writer_.valid(), "stage file already consumed");
        writer_.get();
    }
    void remove_staged() {
        require(::unlink(staging_.c_str()) == 0, "cannot remove staging file");
        owned_ = false;
    }

    std::filesystem::path target_, staging_;
    bool owned_ = false;  // Only inspected after wait/get.
    std::future<void> writer_;
};
