#ifndef FRAMECOPY362_FRAME_HPP
#define FRAMECOPY362_FRAME_HPP

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string_view>

class Frame362 {
public:
    static constexpr std::size_t capacity = 99;

    Frame362() noexcept : size_(0) {}

    Frame362(const Frame362& other) noexcept : size_(other.size_)
    {
        if (size_ != 0) {
            std::memcpy(data_, other.data_, size_);
        }
    }

    Frame362(Frame362&& other) noexcept : size_(other.size_)
    {
        if (size_ != 0) {
            std::memcpy(data_, other.data_, size_);
        }
        other.size_ = 0;
    }

    Frame362& operator=(const Frame362& other) noexcept
    {
        if (this != &other) {
            if (other.size_ != 0) {
                std::memcpy(data_, other.data_, other.size_);
            }
            size_ = other.size_;
        }
        return *this;
    }

    Frame362& operator=(Frame362&& other) noexcept
    {
        if (this != &other) {
            if (other.size_ != 0) {
                std::memcpy(data_, other.data_, other.size_);
            }
            size_ = other.size_;
            other.size_ = 0;
        }
        return *this;
    }

    bool assign(std::string_view value) noexcept
    {
        const std::size_t n = value.size();
        if (n == 0 || n > capacity) {
            clear();
            return false;
        }
        std::memmove(data_, value.data(), n);
        size_ = static_cast<std::uint8_t>(n);
        return true;
    }

    void clear() noexcept
    {
        size_ = 0;
    }

    bool empty() const noexcept
    {
        return size_ == 0;
    }

    std::string_view view() const & noexcept
    {
        return std::string_view(data_, size_);
    }

    std::string_view view() const && = delete;

private:
    char data_[capacity];
    std::uint8_t size_;
};

#endif
