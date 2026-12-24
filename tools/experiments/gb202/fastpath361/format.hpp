#ifndef FASTPATH361_FORMAT_HPP
#define FASTPATH361_FORMAT_HPP

#include <cstddef>
#include <cstdint>
#include <limits>
#include <ostream>
#include <string_view>
#include <type_traits>

namespace fast361_detail {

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

} // namespace fast361_detail

inline bool fast361(std::ostream& out, std::int64_t stamp,
                    std::uint64_t completed, int duty)
{
    constexpr std::size_t kStampChars =
        static_cast<std::size_t>(std::numeric_limits<std::int64_t>::digits) + 2;
    constexpr std::size_t kCompletedChars =
        static_cast<std::size_t>(std::numeric_limits<std::uint64_t>::digits) + 1;
    constexpr std::size_t kDutyChars =
        static_cast<std::size_t>(std::numeric_limits<int>::digits) + 2;

    char buffer[7 + kStampChars + 1 + kCompletedChars + 1 + kDutyChars];
    char* p = buffer;

    constexpr char kPrefix[] = "NPROG1 ";
    for (std::size_t i = 0; i < sizeof(kPrefix) - 1; ++i) {
        *p++ = kPrefix[i];
    }

    p = fast361_detail::append_signed(p, stamp);
    *p++ = ' ';
    p = fast361_detail::append_unsigned(p, completed);
    *p++ = ' ';
    p = fast361_detail::append_signed(p, duty);

    const std::size_t n = static_cast<std::size_t>(p - buffer);
    out << std::string_view(buffer, n) << '\n' << std::flush;
    return static_cast<bool>(out);
}

#endif
