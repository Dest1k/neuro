// SPDX-License-Identifier: MIT
#pragma once
#include "neuro/pearl_input.hpp"
#include <cp_noise.h>
#include <algorithm>
#include <exception>

namespace neuro::pearl {
#include "../rowprep35/row.inc"
PreparedInput prepare_zero_b_forecast(const Request&, const std::function<void()>&,
                                     RowForecast&, std::uint64_t);
#include "../rowowner49/owner.inc"
}
