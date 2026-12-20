#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

#include "pulsebook/order/execution_report.hpp"
#include "pulsebook/risk/risk_guard.hpp"

namespace pulsebook {

struct ManagedOrder {
    OrderRequest request{};
    OrderState state{OrderState::empty};
    Quantity filled_quantity{};
    Quantity leaves_quantity{};
    std::uint64_t last_report_sequence{};
    bool acknowledged{};
    bool cancel_requested{};
};

enum class SubmitStatus : std::uint8_t { submitted, risk_rejected, capacity_full, invalid_id };

template <std::size_t Capacity = 64>
class OrderManager {
public:
    static_assert(Capacity > 0);
    explicit OrderManager(const RiskLimits limits = {}) noexcept : risk_(limits) {}

    [[nodiscard]] SubmitStatus submit(const OrderRequest& order) noexcept {
        // Monotonic IDs prevent reuse even when terminal records are recycled.
        if (order.client_order_id <= highest_id_) {
            return SubmitStatus::invalid_id;
        }
        ManagedOrder* slot{};
        for (auto& candidate : orders_) {
            if (candidate.state == OrderState::empty ||
                (terminal(candidate.state) && !candidate.cancel_requested)) {
                slot = &candidate;
                break;
            }
        }
        if (slot == nullptr) {
            return SubmitStatus::capacity_full;
        }
        if (!risk_.reserve(order)) {
            return SubmitStatus::risk_rejected;
        }
        *slot = {};
        slot->request = order;
        slot->state = OrderState::pending_new;
        slot->leaves_quantity = order.quantity;
        highest_id_ = order.client_order_id;
        return SubmitStatus::submitted;
    }

    [[nodiscard]] bool request_cancel(const std::uint64_t id) noexcept {
        auto* order = lookup(id);
        if (order == nullptr || terminal(order->state) || order->cancel_requested) {
            return false;
        }
        order->cancel_requested = true;
        order->state = OrderState::pending_cancel;
        return true;
    }

    [[nodiscard]] ReportStatus on_report(const ExecutionReport& report) noexcept {
        auto* order = lookup(report.client_order_id);
        if (order == nullptr) {
            return ReportStatus::unknown_order;
        }
        if (report.sequence == 0) {
            return ReportStatus::invalid;
        }
        if (report.sequence == order->last_report_sequence) {
            return ReportStatus::duplicate;
        }
        if (report.sequence < order->last_report_sequence) {
            return ReportStatus::stale;
        }
        if (report.type != ReportType::fill &&
            (report.last_quantity != 0 || report.last_price_ticks != 0)) {
            return ReportStatus::invalid;
        }
        const bool active = order->leaves_quantity != 0 && !terminal(order->state);
        switch (report.type) {
            case ReportType::accepted:
                if ((!active && order->state != OrderState::filled) || order->acknowledged) {
                    return ReportStatus::invalid;
                }
                order->acknowledged = true;
                if (!order->cancel_requested && active) {
                    order->state = order->filled_quantity ? OrderState::partially_filled : OrderState::live;
                }
                break;
            case ReportType::rejected:
                if (!active || order->acknowledged ||
                    !risk_.release(order->request, order->leaves_quantity)) {
                    return ReportStatus::invalid;
                }
                order->leaves_quantity = 0;
                order->cancel_requested = false;
                order->state = OrderState::rejected;
                break;
            case ReportType::fill: {
                if (!active || report.last_quantity == 0 ||
                    report.last_quantity > order->leaves_quantity || report.last_price_ticks <= 0 ||
                    (order->request.side == Side::buy
                        ? report.last_price_ticks > order->request.price_ticks
                        : report.last_price_ticks < order->request.price_ticks)) {
                    return ReportStatus::invalid;
                }
                const bool complete = report.last_quantity == order->leaves_quantity;
                if (!risk_.fill(order->request, report.last_quantity, complete)) {
                    return ReportStatus::invalid;
                }
                order->filled_quantity += report.last_quantity;
                order->leaves_quantity -= report.last_quantity;
                order->state = complete ? OrderState::filled : order->cancel_requested
                    ? OrderState::pending_cancel : OrderState::partially_filled;
                break;
            }
            case ReportType::canceled:
                if (!active || !order->acknowledged ||
                    !risk_.release(order->request, order->leaves_quantity)) {
                    return ReportStatus::invalid;
                }
                order->leaves_quantity = 0;
                order->cancel_requested = false;
                order->state = OrderState::canceled;
                break;
            case ReportType::cancel_rejected:
                if (!order->cancel_requested || !order->acknowledged ||
                    (!active && order->state != OrderState::filled)) {
                    return ReportStatus::invalid;
                }
                order->cancel_requested = false;
                if (active) {
                    order->state = order->filled_quantity == 0 ? OrderState::live : OrderState::partially_filled;
                }
                break;
            default:
                return ReportStatus::invalid;
        }
        order->last_report_sequence = report.sequence;
        return ReportStatus::applied;
    }

    [[nodiscard]] const ManagedOrder* find(const std::uint64_t id) const noexcept {
        for (const auto& order : orders_) {
            if (order.state != OrderState::empty && order.request.client_order_id == id) {
                return &order;
            }
        }
        return nullptr;
    }

    [[nodiscard]] const std::array<ManagedOrder, Capacity>& records() const noexcept { return orders_; }
    [[nodiscard]] const RiskGuard& risk() const noexcept { return risk_; }
    void set_kill_switch(const bool enabled) noexcept { risk_.set_kill_switch(enabled); }

private:
    ManagedOrder* lookup(const std::uint64_t id) noexcept {
        for (auto& order : orders_) {
            if (order.state != OrderState::empty && order.request.client_order_id == id) {
                return &order;
            }
        }
        return nullptr;
    }

    RiskGuard risk_{};
    std::array<ManagedOrder, Capacity> orders_{};
    std::uint64_t highest_id_{};
};

}  // namespace pulsebook
