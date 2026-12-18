#pragma once

#include <algorithm>
#include <cstdint>
#include <limits>
#include <stdexcept>

#include "pulsebook/engine/trading_engine.hpp"
#include "pulsebook/sim/local_exchange.hpp"

namespace pulsebook::sim {

struct ExchangeStats {
    std::uint64_t accepted{}, rejected{}, fill_reports{}, buy_shares{}, sell_shares{};
    std::uint64_t canceled{}, cancel_rejected{}, cancel_requests{}, timestamp_regressions{};
};

// Connects the engine's client state to a local venue. Virtual deadlines run
// even across gaps in market data; they never wait for the next market event.
template <std::size_t Capacity = 64>
class ExchangeSession {
public:
    ExchangeSession(TradingEngine<Capacity>& engine, const ExchangeConfig config = {},
                    const std::uint64_t cancel_after_ns = 1'000'000)
        : engine_(engine), exchange_(config), cancel_after_ns_(cancel_after_ns) {
        if (cancel_after_ns == 0 || cancel_after_ns > 60'000'000'000ULL) {
            throw std::invalid_argument("Order lifetime must be between 1 ns and 60 seconds");
        }
    }

    void advance(std::uint64_t timestamp) {
        if (timestamp < exchange_.now()) {
            ++stats_.timestamp_regressions;
            timestamp = exchange_.now();
        }
        for (;;) {
            auto deadline = std::numeric_limits<std::uint64_t>::max();
            for (const auto& order : exchange_.orders()) {
                if ((order.pending_new || order.live) && !order.cancel_pending) {
                    deadline = std::min(deadline, add_time(order.submitted_at, cancel_after_ns_));
                }
            }
            if (deadline > timestamp) { break; }
            advance_exchange(deadline);
            cancel_expired();
        }
        advance_exchange(timestamp);
    }

    void on_market(const BookSnapshot& snapshot) {
        advance(snapshot.exchange_timestamp_ns);
        exchange_.set_book(snapshot);
        advance_exchange(exchange_.now());
    }

    void submit(const OrderRequest& order) {
        while (!exchange_.submit(order)) { drain_required(); }
        advance_exchange(exchange_.now());
    }

    void finish() {
        drain();
        for (const auto& order : exchange_.orders()) {
            if ((order.pending_new || order.live) && !order.cancel_pending) {
                cancel(order.request.client_order_id);
            }
        }
        const auto& config = exchange_.config();
        advance_exchange(add_time(exchange_.now(), config.ack_delay_ns + config.cancel_delay_ns + 1));
        if (engine_.risk().outstanding_orders() != 0 || engine_.risk().pending_buy() != 0 ||
            engine_.risk().pending_sell() != 0 || engine_.risk().pending_notional() != 0) {
            throw std::runtime_error("Simulator shutdown left reserved exposure");
        }
        for (const auto& order : engine_.orders().records()) {
            if (order.cancel_requested) {
                throw std::runtime_error("Simulator shutdown left an unresolved cancellation");
            }
        }
    }

    [[nodiscard]] const ExchangeStats& stats() const noexcept { return stats_; }
    [[nodiscard]] std::uint64_t now() const noexcept { return exchange_.now(); }

private:
    static std::uint64_t add_time(const std::uint64_t time, const std::uint64_t delay) {
        if (delay >= std::numeric_limits<std::uint64_t>::max() - time) {
            throw std::overflow_error("Simulator timestamp overflow");
        }
        return time + delay;
    }

    void cancel(const std::uint64_t id) {
        if (!engine_.request_cancel(id) || !exchange_.request_cancel(id)) {
            throw std::runtime_error("Client and simulator disagree on cancellation");
        }
        ++stats_.cancel_requests;
    }

    void cancel_expired() {
        for (const auto& order : exchange_.orders()) {
            if ((order.pending_new || order.live) && !order.cancel_pending &&
                add_time(order.submitted_at, cancel_after_ns_) <= exchange_.now()) {
                cancel(order.request.client_order_id);
            }
        }
    }

    std::size_t drain() {
        std::size_t count{};
        ExecutionReport report;
        while (exchange_.pop_report(report)) {
            const auto* order = engine_.orders().find(report.client_order_id);
            if (order == nullptr) { throw std::runtime_error("Unknown simulator order report"); }
            const auto side = order->request.side;
            if (engine_.on_execution_report(report) != ReportStatus::applied) {
                throw std::runtime_error("Invalid simulator execution report");
            }
            switch (report.type) {
                case ReportType::accepted: ++stats_.accepted; break;
                case ReportType::rejected: ++stats_.rejected; break;
                case ReportType::fill:
                    ++stats_.fill_reports;
                    (side == Side::buy ? stats_.buy_shares : stats_.sell_shares) += report.last_quantity;
                    break;
                case ReportType::canceled: ++stats_.canceled; break;
                case ReportType::cancel_rejected: ++stats_.cancel_rejected; break;
            }
            ++count;
        }
        if (engine_.risk().position() != static_cast<std::int64_t>(stats_.buy_shares) -
                                       static_cast<std::int64_t>(stats_.sell_shares)) {
            throw std::runtime_error("Filled position disagrees with simulator executions");
        }
        return count;
    }

    void drain_required() {
        if (drain() == 0) { throw std::runtime_error("Simulator report queue made no progress"); }
    }

    void advance_exchange(const std::uint64_t target) {
        while (!exchange_.advance(target)) { drain_required(); }
        drain();
    }

    TradingEngine<Capacity>& engine_;
    LocalExchange<Capacity> exchange_;
    std::uint64_t cancel_after_ns_;
    ExchangeStats stats_{};
};

}  // namespace pulsebook::sim
