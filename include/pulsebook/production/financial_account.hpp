#pragma once
#include <algorithm>
#include <cstdint>
#include <limits>
#include <stdexcept>

namespace pulsebook::production {
inline std::int64_t checked_add(std::int64_t left, std::int64_t right) {
  std::int64_t result{};
  if (__builtin_add_overflow(left, right, &result) ||
      result == std::numeric_limits<std::int64_t>::min())
    throw std::runtime_error("financial addition overflow");
  return result;
}
inline std::int64_t checked_multiply(std::int64_t left, std::int64_t right) {
  std::int64_t result{};
  if (__builtin_mul_overflow(left, right, &result) ||
      result == std::numeric_limits<std::int64_t>::min())
    throw std::runtime_error("financial multiplication overflow");
  return result;
}
inline std::int64_t magnitude(std::int64_t value) {
  if (value == std::numeric_limits<std::int64_t>::min())
    throw std::runtime_error("financial magnitude overflow");
  return value < 0 ? -value : value;
}
// Accounting kernel used by ExecutionEngine. The caller must validate execution
// identity, order leaves, risk and durability before publication. This class is
// NOT an OMS, risk engine or execution deduplicator by itself. One owner;
// strong exception guarantee; integer price units, no fees/FX.
struct FinancialAccount {
  std::int64_t position{}, cash{}, cost{}, realized{};
  void fill(bool buy, std::uint32_t quantity, std::int64_t price) {
    if (!quantity || price <= 0)
      throw std::runtime_error("financial execution field");
    const std::int64_t signed_quantity =
        buy ? quantity : -static_cast<std::int64_t>(quantity);
    auto next = *this;
    next.position = checked_add(position, signed_quantity);
    if (magnitude(position) > 1'000'000'000 ||
        magnitude(next.position) > 1'000'000'000)
      throw std::runtime_error("financial position capacity");
    next.cash = checked_add(cash, -checked_multiply(signed_quantity, price));
    const auto absolute_position = magnitude(position);
    const auto closing =
        (position > 0 && !buy) || (position < 0 && buy)
            ? std::min<std::int64_t>(absolute_position, quantity)
            : 0;
    if (!closing) {
      next.cost = checked_add(cost, checked_multiply(signed_quantity, price));
    } else {
      // Division before multiplication bounds intermediates while preserving
      // floor(abs(cost)*closing/abs(position)) exactly. Remainder product is
      // bounded by the explicit 1e9 position cap (less than 1e18).
      const auto basis = magnitude(cost);
      const auto allocated =
          checked_add(checked_multiply(basis / absolute_position, closing),
                      checked_multiply(basis % absolute_position, closing) /
                          absolute_position);
      auto pnl = checked_add(checked_multiply(price, closing), -allocated);
      if (position < 0)
        pnl = -pnl;
      next.realized = checked_add(realized, pnl);
      if (quantity < absolute_position)
        next.cost = checked_add(cost, position > 0 ? -allocated : allocated);
      else if (quantity == absolute_position)
        next.cost = 0;
      else
        next.cost = checked_multiply(next.position, price);
    }
    *this = next;
  }
  [[nodiscard]] std::int64_t unrealized(std::int64_t mark) const {
    if (mark <= 0)
      throw std::runtime_error("financial mark");
    return checked_add(checked_multiply(position, mark), -cost);
  }
};
} // namespace pulsebook::production
