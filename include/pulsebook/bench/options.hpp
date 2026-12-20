#pragma once

#include <charconv>
#include <cmath>
#include <stdexcept>
#include <string_view>
#include <type_traits>

namespace pulsebook::bench {
template <class T> T number(const std::string_view text) {
  T value{};
  const auto result =
      std::from_chars(text.data(), text.data() + text.size(), value);
  if (text.empty() || result.ec != std::errc{} ||
      result.ptr != text.data() + text.size())
    throw std::invalid_argument("Invalid numeric option");
  if constexpr (std::is_floating_point_v<T>)
    if (!std::isfinite(value))
      throw std::invalid_argument("Numeric option must be finite");
  return value;
}
} // namespace pulsebook::bench
