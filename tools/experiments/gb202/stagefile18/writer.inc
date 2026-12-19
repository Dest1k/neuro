// SPDX-License-Identifier: MIT
// One ledger owns this object. It consumes the previous future before
// submitting again, and destroys the writer only after the last StageFile.
class StageWriter {
public:
    StageWriter() = default;
    StageWriter(const StageWriter&) = delete;
    StageWriter& operator=(const StageWriter&) = delete;
    StageWriter(StageWriter&&) = delete;
    StageWriter& operator=(StageWriter&&) = delete;

    ~StageWriter() noexcept {
        {
            std::lock_guard<std::mutex> lock(mutex_);
            stop_ = true;
        }
        cv_.notify_one();
        if (worker_.joinable()) worker_.join();
    }

    std::future<void> submit(std::packaged_task<void()> task) {
        std::future<void> done = task.get_future();
        std::unique_lock<std::mutex> lock(mutex_);
        if (task_.valid()) throw std::logic_error("stage writer already has a task");
        if (!worker_.joinable()) {
            try {
                worker_ = std::thread([this] { run(); });
            } catch (const std::system_error&) {
                // No work has been handed off. Keep the same future on fallback.
                lock.unlock();
                task();
                return done;
            }
        }
        task_ = std::move(task);
        lock.unlock();
        cv_.notify_one();
        return done;
    }

private:
    void run() {
        for (;;) {
            std::packaged_task<void()> task;
            {
                std::unique_lock<std::mutex> lock(mutex_);
                cv_.wait(lock, [this] { return task_.valid() || stop_; });
                if (!task_.valid()) return;
                task = std::move(task_);
            }
            task();  // packaged_task stores the callable's exception in the future.
        }
    }

    std::mutex mutex_;
    std::condition_variable cv_;
    std::thread worker_;
    std::packaged_task<void()> task_;
    bool stop_ = false;
};
