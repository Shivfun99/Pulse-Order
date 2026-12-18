#pragma once

#include <cstdint>

#include "pulsebook/common/types.hpp"

namespace pulsebook {

enum class ReportType : std::uint8_t { accepted, rejected, fill, canceled, cancel_rejected };
enum class RejectReason : std::uint8_t { none, invalid_order, capacity, injected, too_late };

// Local simulator messages, not an implementation of a venue wire protocol.
struct ExecutionReport {
    std::uint64_t client_order_id{};
    std::uint64_t sequence{};
    ReportType type{ReportType::accepted};
    Quantity last_quantity{};
    PriceTicks last_price_ticks{};
    RejectReason reason{RejectReason::none};
    std::uint64_t timestamp_ns{};
};

enum class ReportStatus : std::uint8_t { applied, duplicate, stale, unknown_order, invalid };
enum class OrderState : std::uint8_t {
    empty, pending_new, live, partially_filled, pending_cancel, filled, canceled, rejected
};

inline bool terminal(const OrderState state) noexcept {
    return state == OrderState::filled || state == OrderState::canceled || state == OrderState::rejected;
}

inline const char* order_state_name(const OrderState state) noexcept {
    switch (state) {
        case OrderState::empty: return "EMPTY";
        case OrderState::pending_new: return "PENDING_NEW";
        case OrderState::live: return "LIVE";
        case OrderState::partially_filled: return "PARTIALLY_FILLED";
        case OrderState::pending_cancel: return "PENDING_CANCEL";
        case OrderState::filled: return "FILLED";
        case OrderState::canceled: return "CANCELED";
        case OrderState::rejected: return "REJECTED";
    }
    return "UNKNOWN";
}

}  // namespace pulsebook
