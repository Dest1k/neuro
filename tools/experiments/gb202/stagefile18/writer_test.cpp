// SPDX-License-Identifier: MIT
// Build independently with a C++17 compiler and -pthread.
#include <chrono>
#include <condition_variable>
#include <future>
#include <iostream>
#include <mutex>
#include <stdexcept>
#include <string>
#include <system_error>
#include <thread>
#include <utility>
#include "writer.inc"

namespace {
void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

void exercise(bool fail_create) {
    const auto caller = std::this_thread::get_id();
    std::thread::id worker;
    unsigned count = 0;
    std::future<void> last;
    {
        StageWriter writer;
        auto failed = writer.submit(std::packaged_task<void()>([&] {
            worker = std::this_thread::get_id();
            ++count;
            throw std::runtime_error("write error");
        }));
        failed.wait();
        check((caller == worker) == fail_create && count == 1, "wrong fallback or call count");
        bool caught = false;
        try {
            failed.get();
        } catch (const std::runtime_error& e) {
            caught = std::string(e.what()) == "write error";
        }
        check(caught, "original failure did not reach owner");
        if (fail_create) return;

        auto write = [&] {
            check(std::this_thread::get_id() == worker, "worker changed");
            ++count;
        };
        // Ownership moves to a different caller and back, never concurrent.
        auto other = std::async(std::launch::async, [&] {
            for (unsigned i = 0; i < 256; ++i)
                writer.submit(std::packaged_task<void()>(write)).get();
        });
        other.get();
        last = writer.submit(std::packaged_task<void()>(write));
        // Destroy without waiting on last. The owner must join the worker.
    }
    check(last.wait_for(std::chrono::seconds(0)) == std::future_status::ready, "early return");
    last.get();
    check(count == 258, "lost or repeated task");
}
}

int main(int argc, char** argv) {
    try {
        check(argc == 1 || (argc == 2 && std::string(argv[1]) == "--fail-create"),
              "usage: writer_test [--fail-create]");
        exercise(argc == 2);
        std::cout << (argc == 1 ? "reuse and drain" : "inline fallback") << " passed\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
