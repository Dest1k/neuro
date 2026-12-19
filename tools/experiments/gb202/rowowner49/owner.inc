// SPDX-License-Identifier: MIT
// Include inside namespace neuro::pearl after the ROWUSE47 implementation.
#if defined(NEURO_ROWUSE47) && !defined(NEURO_ROWOWNER49_INCLUDED)
#define NEURO_ROWOWNER49_INCLUDED

// Synchronous only. Each guard must expire before its owner. Keep its Request
// alive and unchanged through the callback. Never enqueue a delayed callback.
class RowOwner {
public:
    class Attempt;

    RowOwner()
        : scratch_(static_cast<std::size_t>(1536) * static_cast<std::size_t>(fullk::inner)) {}
    RowOwner(const RowOwner&) = delete;
    RowOwner& operator=(const RowOwner&) = delete;
    RowOwner(RowOwner&&) = delete;
    RowOwner& operator=(RowOwner&&) = delete;

    // ROWPEND48 callback. It prepares at most one forecast for the armed attempt.
    static void pending(void* opaque) noexcept {
        if (opaque) static_cast<RowOwner*>(opaque)->prepare_pending();
    }

    // Call after the current prepare_zero_b with the still-live Request, its
    // signal stamp and the nonzero generation of the current job ticket.
    // Keep the returned guard alive through compute and the result check.
    Attempt arm(const Request&&, std::uint64_t, std::uint64_t) = delete;
    [[nodiscard]] Attempt arm(const Request& current, std::uint64_t stamp,
                std::uint64_t generation) noexcept;

    // Call after the next attempt has been normally reserved. A confirmed row
    // is handed to prepare_zero_b_forecast exactly once with the current
    // generation; otherwise the ordinary prepare_zero_b is used.
    PreparedInput prepare_next(const Request& next, const std::function<void()>& control,
                               std::uint64_t generation) {
        const bool use_forecast = confirmed_ && forecast_.valid && generation != 0 &&
                                  generation == generation_;
        armed_ = false;
        prepared_ = false;
        confirmed_ = false;
        live_ = nullptr;
        stamp_ = 0;
        generation_ = 0;
        if (use_forecast)
            return prepare_zero_b_forecast(next, control, forecast_, generation);
        forecast_.valid = false;
        return prepare_zero_b(next, control);
    }

    // Explicit discard for a stopped series or other end-of-attempt path.
    void reset() noexcept { discard(); }

private:
    void prepare_pending() noexcept {
        if (!armed_ || prepared_ || !live_)
            return;
        prepared_ = true;
        const Request* request = live_;
        live_ = nullptr;
        forecast_.prepare(*request, stamp_, generation_, scratch_);
    }

    void keep_miss(std::uint64_t generation, bool current_and_admitted) noexcept {
        if (prepared_ && forecast_.valid && generation != 0 &&
            generation == generation_ && current_and_admitted) {
            confirmed_ = true;
            return;
        }
        discard();
    }

    void discard() noexcept {
        armed_ = false;
        prepared_ = false;
        confirmed_ = false;
        live_ = nullptr;
        stamp_ = 0;
        generation_ = 0;
        forecast_.valid = false;
    }

    std::vector<std::int8_t> scratch_;
    RowForecast forecast_{};
    const Request* live_ = nullptr;
    std::uint64_t stamp_ = 0;
    std::uint64_t generation_ = 0;
    std::uint64_t epoch_ = 0;
    bool armed_ = false;
    bool prepared_ = false;
    bool confirmed_ = false;
};

class RowOwner::Attempt {
    RowOwner* owner_ = nullptr;
    std::uint64_t epoch_ = 0;
    int uncaught_ = 0;

    friend class RowOwner;
    Attempt(RowOwner* owner, std::uint64_t epoch, int uncaught) noexcept
        : owner_(owner), epoch_(epoch), uncaught_(uncaught) {}

public:
    Attempt(const Attempt&) = delete;
    Attempt& operator=(const Attempt&) = delete;
    Attempt(Attempt&& other) noexcept
        : owner_(other.owner_), epoch_(other.epoch_), uncaught_(other.uncaught_) {
        other.owner_ = nullptr;
    }
    Attempt& operator=(Attempt&& other) noexcept {
        if (this != &other) {
            expire();
            owner_ = other.owner_;
            epoch_ = other.epoch_;
            uncaught_ = other.uncaught_;
            other.owner_ = nullptr;
        }
        return *this;
    }
    ~Attempt() noexcept { expire(); }

    // Call only after a confirmed miss. The owner also requires the current
    // generation and the caller's current-job/admission predicate.
    void keep_miss(std::uint64_t generation, bool current_and_admitted) noexcept {
        if (owner_ && owner_->epoch_ == epoch_)
            owner_->keep_miss(generation, current_and_admitted);
    }

    void discard() noexcept {
        if (owner_ && owner_->epoch_ == epoch_)
            owner_->discard();
        owner_ = nullptr;
    }

private:
    void expire() noexcept {
        if (!owner_)
            return;
        if (owner_->epoch_ == epoch_ &&
            (std::uncaught_exceptions() > uncaught_ || !owner_->confirmed_))
            owner_->discard();
        owner_ = nullptr;
    }
};

inline RowOwner::Attempt RowOwner::arm(const Request& current, std::uint64_t stamp,
                                       std::uint64_t generation) noexcept {
    live_ = &current;
    stamp_ = stamp;
    generation_ = generation;
    armed_ = stamp != 0 && generation != 0;
    prepared_ = false;
    confirmed_ = false;
    forecast_.valid = false;
    ++epoch_;
    if (epoch_ == 0)
        ++epoch_;
    return Attempt(this, epoch_, std::uncaught_exceptions());
}

#endif
