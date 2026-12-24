// SPDX-License-Identifier: MIT
#ifndef DRAINFORMAT461_DRAINFORMAT461_HPP
#define DRAINFORMAT461_DRAINFORMAT461_HPP

#include <cstddef>
#include <cstdint>
#include <limits>
#include <ostream>
#include <string_view>
#include <type_traits>

namespace drainformat461_detail {

template <typename Unsigned>
inline char* append_unsigned(char* p, Unsigned value) noexcept
{
    constexpr std::size_t kTmp =
        static_cast<std::size_t>(std::numeric_limits<Unsigned>::digits) + 1;
    char tmp[kTmp];
    char* q = tmp + kTmp;

    do {
        *--q = static_cast<char>('0' + static_cast<int>(value % 10));
        value /= 10;
    } while (value != 0);

    while (q != tmp + kTmp) {
        *p++ = *q++;
    }
    return p;
}

template <typename Signed>
inline char* append_signed(char* p, Signed value) noexcept
{
    using Unsigned = std::make_unsigned_t<Signed>;
    if (value < 0) {
        *p++ = '-';
        return append_unsigned(
            p, static_cast<Unsigned>(0) - static_cast<Unsigned>(value));
    }
    return append_unsigned(p, static_cast<Unsigned>(value));
}

} // namespace drainformat461_detail

inline bool drain1(std::ostream& out, std::int64_t sequence,
                   std::int64_t seen, std::int64_t admitted,
                   std::int64_t submit, std::int64_t done,
                   std::int64_t ack)
{
    constexpr std::size_t kSignedChars =
        static_cast<std::size_t>(std::numeric_limits<std::int64_t>::digits10)
        + 2;
    constexpr std::size_t kPrefixChars = sizeof("NDRAIN1 ") - 1;
    char buffer[kPrefixChars + 6 * kSignedChars + 5];
    char* p = buffer;

    constexpr char kPrefix[] = "NDRAIN1 ";
    for (std::size_t i = 0; i < sizeof(kPrefix) - 1; ++i) {
        *p++ = kPrefix[i];
    }

    p = drainformat461_detail::append_signed(p, sequence);
    *p++ = ' ';
    p = drainformat461_detail::append_signed(p, seen);
    *p++ = ' ';
    p = drainformat461_detail::append_signed(p, admitted);
    *p++ = ' ';
    p = drainformat461_detail::append_signed(p, submit);
    *p++ = ' ';
    p = drainformat461_detail::append_signed(p, done);
    *p++ = ' ';
    p = drainformat461_detail::append_signed(p, ack);

    const std::size_t n = static_cast<std::size_t>(p - buffer);
    out << std::string_view(buffer, n) << '\n' << std::flush;
    return bool(out);
}

// generation must already be exactly 32 hex characters.
inline bool drain2(std::ostream& out, std::int64_t sequence,
                   std::int64_t seen, std::int64_t admitted,
                   std::int64_t submit, std::int64_t done,
                   std::int64_t ack, std::uint64_t completed,
                   std::string_view generation)
{
    constexpr std::size_t kSignedChars =
        static_cast<std::size_t>(std::numeric_limits<std::int64_t>::digits10)
        + 2;
    constexpr std::size_t kUnsignedChars =
        static_cast<std::size_t>(std::numeric_limits<std::uint64_t>::digits10)
        + 1;
    constexpr std::size_t kGenerationChars = 32;
    constexpr std::size_t kPrefixChars = sizeof("NDRAIN2 ") - 1;
    char buffer[kPrefixChars + 6 * kSignedChars + 7 + kUnsignedChars
                + kGenerationChars];
    char* p = buffer;

    constexpr char kPrefix[] = "NDRAIN2 ";
    for (std::size_t i = 0; i < sizeof(kPrefix) - 1; ++i) {
        *p++ = kPrefix[i];
    }

    p = drainformat461_detail::append_signed(p, sequence);
    *p++ = ' ';
    p = drainformat461_detail::append_signed(p, seen);
    *p++ = ' ';
    p = drainformat461_detail::append_signed(p, admitted);
    *p++ = ' ';
    p = drainformat461_detail::append_signed(p, submit);
    *p++ = ' ';
    p = drainformat461_detail::append_signed(p, done);
    *p++ = ' ';
    p = drainformat461_detail::append_signed(p, ack);
    *p++ = ' ';
    p = drainformat461_detail::append_unsigned(p, completed);
    *p++ = ' ';
    for (std::size_t i = 0; i < kGenerationChars; ++i) {
        *p++ = generation[i];
    }

    const std::size_t n = static_cast<std::size_t>(p - buffer);
    out << std::string_view(buffer, n) << '\n' << std::flush;
    return bool(out);
}

#endif
