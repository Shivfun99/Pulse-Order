#pragma once

#include <cstdint>
#include <limits>

#include "pulsebook/order/order_request.hpp"

namespace pulsebook {

struct RiskLimits {
    Quantity max_order_quantity{100};
    std::int64_t max_absolute_position{10000};
    std::uint64_t max_notional_ticks{5'000'000'000ULL};
    std::uint32_t max_outstanding_orders{1024};
    std::uint64_t max_order_notional_ticks{std::numeric_limits<std::uint64_t>::max()};
};

// Aggregate reservations. OrderManager owns order identity and validates reports.
class RiskGuard {
public:
    explicit RiskGuard(const RiskLimits limits = {}) noexcept : limits_(limits) {}

    [[nodiscard]] bool reserve(const OrderRequest& order) noexcept {
        if (kill_switch_ || !is_valid_side(order.side) || order.order_kind != OrderKind::limit ||
            order.quantity == 0 || order.quantity > limits_.max_order_quantity ||
            order.price_ticks <= 0 || limits_.max_absolute_position < 0 ||
            outstanding_orders_ >= limits_.max_outstanding_orders) {
            return false;
        }
        const auto limit = static_cast<std::uint64_t>(limits_.max_absolute_position);
        const auto absolute_position = absolute_value(position_);
        // Opposite-side pending orders cannot offset each other: either side
        // may fill first. Compute headroom without overflowing signed integers.
        const auto buy_room = position_ >= 0 ? limit - absolute_position : limit + absolute_position;
        const auto sell_room = position_ <= 0 ? limit - absolute_position : limit + absolute_position;
        const auto pending = order.side == Side::buy ? pending_buy_ : pending_sell_;
        const auto room = order.side == Side::buy ? buy_room : sell_room;
        if (pending > room || order.quantity > room - pending) {
            return false;
        }
        const auto price = static_cast<std::uint64_t>(order.price_ticks);
        if (order.quantity > limits_.max_order_notional_ticks / price) { return false; }
        // At submission, value filled position at this order's limit price and
        // add gross pending notional at each pending order's own limit price.
        if (absolute_position > limits_.max_notional_ticks / price) {
            return false;
        }
        const auto budget = limits_.max_notional_ticks - absolute_position * price;
        if (pending_notional_ > budget || order.quantity > (budget - pending_notional_) / price) {
            return false;
        }
        if (order.side == Side::buy) {
            pending_buy_ += order.quantity;
        } else {
            pending_sell_ += order.quantity;
        }
        pending_notional_ += static_cast<std::uint64_t>(order.quantity) * price;
        ++outstanding_orders_;
        return true;
    }

    [[nodiscard]] bool fill(const OrderRequest& order, const Quantity quantity,
                            const bool completes_order) noexcept {
        if (!can_remove(order, quantity)) {
            return false;
        }
        remove_reservation(order, quantity);
        position_ += order.side == Side::buy ? static_cast<std::int64_t>(quantity)
                                            : -static_cast<std::int64_t>(quantity);
        if (completes_order) {
            --outstanding_orders_;
        }
        return true;
    }

    [[nodiscard]] bool release(const OrderRequest& order, const Quantity remaining) noexcept {
        if (!can_remove(order, remaining)) {
            return false;
        }
        remove_reservation(order, remaining);
        --outstanding_orders_;
        return true;
    }

    void set_kill_switch(const bool enabled) noexcept { kill_switch_ = enabled; }
    [[nodiscard]] std::int64_t position() const noexcept { return position_; }
    [[nodiscard]] std::uint64_t pending_buy() const noexcept { return pending_buy_; }
    [[nodiscard]] std::uint64_t pending_sell() const noexcept { return pending_sell_; }
    [[nodiscard]] std::uint64_t pending_notional() const noexcept { return pending_notional_; }
    [[nodiscard]] std::uint32_t outstanding_orders() const noexcept { return outstanding_orders_; }

private:
    static std::uint64_t absolute_value(const std::int64_t value) noexcept {
        return value >= 0 ? static_cast<std::uint64_t>(value)
                          : static_cast<std::uint64_t>(-(value + 1)) + 1U;
    }

    bool can_remove(const OrderRequest& order, const Quantity quantity) const noexcept {
        if (!is_valid_side(order.side) || order.price_ticks <= 0 || quantity == 0 ||
            quantity > order.quantity || outstanding_orders_ == 0) {
            return false;
        }
        const auto pending = order.side == Side::buy ? pending_buy_ : pending_sell_;
        const auto price = static_cast<std::uint64_t>(order.price_ticks);
        return pending >= quantity && quantity <= pending_notional_ / price;
    }

    void remove_reservation(const OrderRequest& order, const Quantity quantity) noexcept {
        if (order.side == Side::buy) {
            pending_buy_ -= quantity;
        } else {
            pending_sell_ -= quantity;
        }
        pending_notional_ -= static_cast<std::uint64_t>(quantity) *
                             static_cast<std::uint64_t>(order.price_ticks);
    }

    RiskLimits limits_{};
    std::int64_t position_{};
    std::uint64_t pending_buy_{};
    std::uint64_t pending_sell_{};
    std::uint64_t pending_notional_{};
    std::uint32_t outstanding_orders_{};
    bool kill_switch_{};
};

}  // namespace pulsebook
