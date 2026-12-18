#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <stdexcept>

#include "pulsebook/book/fixed_l2_book.hpp"
#include "pulsebook/order/execution_report.hpp"
#include "pulsebook/order/order_request.hpp"

namespace pulsebook::sim {

struct ExchangeConfig {
    InstrumentId instrument_id{77};
    Quantity max_order_quantity{100};
    Quantity fill_chunk{4};
    std::uint64_t ack_delay_ns{50'000};
    std::uint64_t fill_delay_ns{50'000};
    std::uint64_t cancel_delay_ns{100'000};
    std::uint32_t reject_every{}; // Optional deterministic fault injection.
};

struct ExchangeOrder {
    OrderRequest request{};
    Quantity leaves{};
    std::uint64_t submitted_at{};
    std::uint64_t ack_at{};
    std::uint64_t fill_at{std::numeric_limits<std::uint64_t>::max()};
    std::uint64_t cancel_at{};
    bool pending_new{};
    bool live{};
    bool cancel_pending{};
    bool inject_rejection{};

    [[nodiscard]] bool occupied() const noexcept { return pending_new || live || cancel_pending; }
};

// Single-threaded virtual-time venue. Reports are bounded and ordered. This is
// a snapshot-liquidity model, not a model of historical exchange queue priority.
template <std::size_t Capacity = 64>
class LocalExchange {
public:
    static_assert(Capacity > 0);
    explicit LocalExchange(const ExchangeConfig config = {}) : config_(config) {
        constexpr std::uint64_t minute_ns = 60'000'000'000ULL;
        if (config.fill_chunk == 0 || config.ack_delay_ns > minute_ns ||
            config.fill_delay_ns > minute_ns || config.cancel_delay_ns > minute_ns) {
            throw std::invalid_argument("Invalid simulator fill chunk or delay (maximum 60 seconds)");
        }
    }

    // Call after advancing to the market event's timestamp. No historical
    // snapshot is allowed to affect a fill scheduled before that timestamp.
    void set_book(const BookSnapshot& snapshot) {
        FixedL2Book validator;
        if (snapshot.instrument_id != config_.instrument_id || !validator.replace(snapshot)) {
            throw std::invalid_argument("Invalid simulator book snapshot");
        }
        bids_ = snapshot.bids;
        asks_ = snapshot.asks;
        for (auto& order : orders_) {
            if (order.live && order.fill_at == never) {
                order.fill_at = due(now_, config_.fill_delay_ns);
            }
        }
    }

    // False means the report queue is full: drain it and retry this command.
    [[nodiscard]] bool submit(const OrderRequest& request) {
        if (request.client_order_id == 0 || request.client_order_id <= highest_id_) {
            throw std::invalid_argument("Simulator requires increasing nonzero client order IDs");
        }
        ExchangeOrder* slot{};
        for (auto& order : orders_) {
            if (!order.occupied()) { slot = &order; break; }
        }
        if (slot == nullptr) {
            if (!emit(request.client_order_id, ReportType::rejected, now_, 0, 0, RejectReason::capacity)) {
                return false;
            }
        } else {
            *slot = {};
            slot->request = request;
            slot->leaves = request.quantity;
            slot->submitted_at = now_;
            slot->ack_at = due(now_, config_.ack_delay_ns);
            slot->pending_new = true;
            slot->inject_rejection = config_.reject_every != 0 &&
                                    (submissions_ + 1) % config_.reject_every == 0;
        }
        highest_id_ = request.client_order_id;
        ++submissions_;
        return true;
    }

    [[nodiscard]] bool request_cancel(const std::uint64_t id) noexcept {
        for (auto& order : orders_) {
            if (order.request.client_order_id == id && (order.pending_new || order.live)) {
                if (!order.cancel_pending) {
                    order.cancel_pending = true;
                    order.cancel_at = due(now_, config_.cancel_delay_ns);
                }
                return true;
            }
        }
        return emit(id, ReportType::cancel_rejected, now_, 0, 0, RejectReason::too_late);
    }

    // Process deadlines in time order using the last observed market snapshot.
    // On backpressure the next event is untouched; drain reports and retry.
    [[nodiscard]] bool advance(const std::uint64_t target) {
        if (target < now_ || target == never) {
            throw std::invalid_argument("Simulator clock must be monotonic and finite");
        }
        for (;;) {
            ExchangeOrder* selected{};
            std::uint64_t time = never;
            Event event = Event::fill;
            const auto choose = [&](ExchangeOrder& order, const std::uint64_t candidate,
                                    const Event kind) {
                if (candidate <= target && candidate != never &&
                    (candidate < time || (candidate == time &&
                     (kind < event || (kind == event && selected != nullptr &&
                      order.request.client_order_id < selected->request.client_order_id))))) {
                    selected = &order;
                    time = candidate;
                    event = kind;
                }
            };
            for (auto& order : orders_) {
                if (order.pending_new) {
                    choose(order, order.ack_at, Event::ack);
                } else {
                    if (order.cancel_pending) { choose(order, order.cancel_at, Event::cancel); }
                    if (order.live) { choose(order, order.fill_at, Event::fill); }
                }
            }
            if (selected == nullptr) {
                now_ = target;
                return true;
            }
            now_ = time;
            if (!process(*selected, event, time)) {
                return false;
            }
        }
    }

    [[nodiscard]] bool pop_report(ExecutionReport& report) noexcept {
        if (report_count_ == 0) { return false; }
        report = reports_[report_head_];
        report_head_ = (report_head_ + 1) % reports_.size();
        --report_count_;
        return true;
    }

    [[nodiscard]] const std::array<ExchangeOrder, Capacity>& orders() const noexcept { return orders_; }
    [[nodiscard]] std::uint64_t now() const noexcept { return now_; }
    [[nodiscard]] const ExchangeConfig& config() const noexcept { return config_; }

private:
    static constexpr auto never = std::numeric_limits<std::uint64_t>::max();
    enum class Event : std::uint8_t { ack, cancel, fill };

    static std::uint64_t due(const std::uint64_t time, const std::uint64_t delay) noexcept {
        return delay >= never - time ? never : time + delay;
    }

    bool emit(const std::uint64_t id, const ReportType type, const std::uint64_t time,
              const Quantity quantity = 0, const PriceTicks price = 0,
              const RejectReason reason = RejectReason::none) noexcept {
        if (report_count_ == reports_.size()) { return false; }
        reports_[report_tail_] = {id, sequence_, type, quantity, price, reason, time};
        report_tail_ = (report_tail_ + 1) % reports_.size();
        ++report_count_;
        ++sequence_;
        return true;
    }

    bool process(ExchangeOrder& order, const Event event, const std::uint64_t time) noexcept {
        const auto& request = order.request;
        if (event == Event::ack) {
            const bool valid = request.instrument_id == config_.instrument_id &&
                is_valid_side(request.side) && request.order_kind == OrderKind::limit &&
                request.price_ticks > 0 && request.quantity > 0 &&
                request.quantity <= config_.max_order_quantity;
            if (!valid || order.inject_rejection) {
                if (!emit(request.client_order_id, ReportType::rejected, time, 0, 0,
                          valid ? RejectReason::injected : RejectReason::invalid_order)) { return false; }
                order.pending_new = order.live = order.cancel_pending = false;
                order.leaves = 0;
            } else {
                if (!emit(request.client_order_id, ReportType::accepted, time)) { return false; }
                order.pending_new = false;
                order.live = true;
                order.fill_at = due(time, config_.fill_delay_ns);
                if (order.cancel_pending) { order.cancel_at = std::max(order.cancel_at, time); }
            }
            return true;
        }
        if (event == Event::cancel) {
            const bool dead = order.leaves == 0;
            if (!emit(request.client_order_id, dead ? ReportType::cancel_rejected : ReportType::canceled,
                      time, 0, 0, dead ? RejectReason::too_late : RejectReason::none)) { return false; }
            order.cancel_pending = order.live = false;
            order.leaves = 0;
            order.fill_at = never;
            return true;
        }
        auto& quotes = request.side == Side::buy ? asks_ : bids_;
        for (auto& quote : quotes) {
            const bool marketable = request.side == Side::buy
                ? quote.price_ticks <= request.price_ticks : quote.price_ticks >= request.price_ticks;
            if (!quote.active || quote.quantity == 0 || !marketable) { continue; }
            const auto quantity = std::min({order.leaves, quote.quantity, config_.fill_chunk});
            if (!emit(request.client_order_id, ReportType::fill, time, quantity, quote.price_ticks)) { return false; }
            quote.quantity -= quantity;
            order.leaves -= quantity;
            order.live = order.leaves != 0;
            order.fill_at = order.live ? due(time, config_.fill_delay_ns) : never;
            return true;
        }
        order.fill_at = never; // Retry only after a fresh market snapshot.
        return true;
    }

    ExchangeConfig config_;
    std::array<ExchangeOrder, Capacity> orders_{};
    std::array<BookLevel, kVisibleDepth> bids_{};
    std::array<BookLevel, kVisibleDepth> asks_{};
    std::array<ExecutionReport, Capacity * 4> reports_{};
    std::size_t report_head_{}, report_tail_{}, report_count_{};
    std::uint64_t now_{}, highest_id_{}, submissions_{}, sequence_{1};
};

}  // namespace pulsebook::sim
