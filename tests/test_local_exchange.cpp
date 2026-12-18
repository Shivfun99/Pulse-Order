#include <cassert>
#include <vector>

#include "pulsebook/sim/exchange_session.hpp"

using namespace pulsebook;

OrderRequest buy(const std::uint64_t id, const Quantity quantity = 10) {
    OrderRequest request{};
    request.client_order_id = id;
    request.instrument_id = 77;
    request.side = Side::buy;
    request.order_kind = OrderKind::limit;
    request.price_ticks = 100;
    request.quantity = quantity;
    return request;
}

BookSnapshot book(const std::uint64_t time = 0, const Quantity ask_quantity = 100) {
    BookSnapshot snapshot;
    snapshot.instrument_id = 77;
    snapshot.exchange_timestamp_ns = time;
    snapshot.bids[0] = {99, 100, true};
    snapshot.asks[0] = {100, ask_quantity, true};
    return snapshot;
}

template <std::size_t Capacity>
std::vector<ExecutionReport> advance(sim::LocalExchange<Capacity>& exchange, const std::uint64_t time) {
    std::vector<ExecutionReport> reports;
    bool done;
    do {
        done = exchange.advance(time);
        ExecutionReport report;
        while (exchange.pop_report(report)) { reports.push_back(report); }
    } while (!done);
    return reports;
}

int main() {
    {
        sim::LocalExchange<2> exchange;
        exchange.set_book(book());
        assert(exchange.submit(buy(1)));
        auto reports = advance(exchange, 100'000);
        assert(reports.size() == 2);
        assert(reports[0].type == ReportType::accepted && reports[0].timestamp_ns == 50'000);
        assert(reports[1].type == ReportType::fill && reports[1].last_quantity == 4);
        assert(exchange.request_cancel(1));
        reports = advance(exchange, 200'000);
        assert(reports.size() == 2 && reports[0].type == ReportType::fill);
        assert(reports[0].timestamp_ns == 150'000 && reports[1].type == ReportType::canceled);
        assert(!exchange.orders()[0].occupied());
        assert(exchange.submit(buy(2, 4)));
        reports = advance(exchange, 300'000);
        assert(reports.size() == 2);
        assert(exchange.request_cancel(2)); // Exchange has already filled it.
        reports = advance(exchange, 300'000);
        assert(reports.size() == 1 && reports[0].type == ReportType::cancel_rejected);
    }
    {
        sim::ExchangeConfig config;
        config.cancel_delay_ns = 1; // Before ACK; acceptance must still come first.
        sim::LocalExchange<1> exchange(config);
        assert(exchange.submit(buy(1)) && exchange.request_cancel(1));
        const auto reports = advance(exchange, 1'000'000);
        assert(reports.size() == 2 && reports[0].type == ReportType::accepted);
        assert(reports[1].type == ReportType::canceled && reports[1].timestamp_ns == 50'000);
    }
    {
        sim::LocalExchange<1> exchange;
        exchange.set_book(book());
        assert(exchange.submit(buy(1, 4)));
        assert(advance(exchange, 50'000).size() == 1);
        assert(exchange.request_cancel(1));
        const auto reports = advance(exchange, 150'000);
        assert(reports.size() == 2 && reports[0].type == ReportType::fill);
        assert(reports[1].type == ReportType::cancel_rejected); // Full fill wins.
        assert(!exchange.orders()[0].occupied());
    }
    {
        sim::LocalExchange<2> exchange;
        exchange.set_book(book(0, 5));
        assert(exchange.submit(buy(1)) && exchange.submit(buy(2)));
        const auto reports = advance(exchange, 86'400'000'000'000ULL);
        Quantity filled{};
        for (const auto& report : reports) {
            if (report.type == ReportType::fill) { filled += report.last_quantity; }
        }
        assert(filled == 5); // Shared, finite displayed liquidity; no busy timer loop.
        bool threw{};
        try { (void)exchange.advance(0); } catch (const std::invalid_argument&) { threw = true; }
        assert(threw);
    }
    {
        sim::LocalExchange<1> exchange;
        auto expensive = book();
        expensive.asks[0].price_ticks = 101;
        exchange.set_book(expensive);
        assert(exchange.submit(buy(1)));
        auto reports = advance(exchange, 1'000'000);
        assert(reports.size() == 1 && reports[0].type == ReportType::accepted);
        exchange.set_book(book(1'000'000));
        assert(advance(exchange, 1'049'999).empty());
        reports = advance(exchange, 1'050'000);
        assert(reports.size() == 1 && reports[0].type == ReportType::fill);
        // The later quote cannot fill the order at an earlier timestamp.
    }
    {
        sim::ExchangeConfig config;
        config.fill_chunk = 1;
        config.ack_delay_ns = config.fill_delay_ns = 0;
        sim::LocalExchange<1> exchange(config); // Report capacity 4, but 11 events.
        exchange.set_book(book());
        assert(exchange.submit(buy(1)));
        assert(!exchange.advance(0));
        std::vector<ExecutionReport> reports;
        ExecutionReport report;
        while (exchange.pop_report(report)) { reports.push_back(report); }
        auto remaining = advance(exchange, 0);
        reports.insert(reports.end(), remaining.begin(), remaining.end());
        assert(reports.size() == 11);
        for (std::size_t i = 0; i < reports.size(); ++i) { assert(reports[i].sequence == i + 1); }
        assert(!exchange.orders()[0].occupied()); // Backpressure lost no fills.
        assert(exchange.submit(buy(2)));
        bool threw{};
        try { (void)exchange.submit(buy(2)); } catch (const std::invalid_argument&) { threw = true; }
        assert(threw);
    }
    {
        sim::ExchangeConfig config;
        config.reject_every = 1;
        sim::LocalExchange<1> exchange(config);
        assert(exchange.submit(buy(1)));
        const auto reports = advance(exchange, 100'000);
        assert(reports.size() == 1 && reports[0].reason == RejectReason::injected);
        auto invalid = buy(2);
        invalid.price_ticks = 0;
        assert(exchange.submit(invalid));
        assert(advance(exchange, 200'000)[0].reason == RejectReason::invalid_order);
    }
    {
        // End-to-end engine/session: old quotes and an exact lifetime deadline
        // apply during a long market-data gap; shutdown reconciles everything.
        EngineConfig engine_config;
        engine_config.strategy.order_quantity = 10;
        TradingEngine<4> engine(engine_config);
        sim::ExchangeSession<4> session(engine, {}, 100'000);
        auto snapshot = book();
        for (std::size_t i = 0; i < kVisibleDepth; ++i) {
            snapshot.bids[i] = {99 - static_cast<PriceTicks>(i), 1000, true};
            snapshot.asks[i] = {100 + static_cast<PriceTicks>(i), 10, true};
        }
        session.on_market(snapshot);
        assert(engine.on_book_snapshot(snapshot).status == EngineStatus::order_emitted);
        OrderRequest request;
        assert(engine.pop_order(request));
        session.submit(request);
        assert(engine.risk().position() == 0 && engine.risk().pending_buy() == 10);
        session.advance(1'000'000);
        assert(session.stats().cancel_requests == 1 && session.stats().canceled == 1);
        assert(session.stats().buy_shares == 8 && engine.risk().position() == 8);
        assert(engine.risk().outstanding_orders() == 0);
        session.advance(1); // Historical timestamp regressions are explicit.
        assert(session.stats().timestamp_regressions == 1);
        assert(engine.on_book_snapshot(snapshot).status == EngineStatus::order_emitted);
        assert(engine.pop_order(request));
        session.submit(request);
        session.finish(); // Cancel a pending-new order and wait for ACK/cancel.
        assert(engine.risk().outstanding_orders() == 0 && engine.risk().pending_notional() == 0);
    }
}
