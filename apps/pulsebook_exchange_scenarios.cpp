#include <iostream>
#include <stdexcept>

#include "pulsebook/order/order_manager.hpp"
#include "pulsebook/sim/local_exchange.hpp"

int main() {
    using namespace pulsebook;
    try {
        sim::ExchangeConfig config;
        config.reject_every = 2;
        sim::LocalExchange<8> exchange(config);
        OrderManager<8> client;
        BookSnapshot book;
        book.instrument_id = 77;
        book.bids[0] = {99, 100, true};
        book.asks[0] = {100, 100, true};
        exchange.set_book(book);
        const auto drain = [&] {
            ExecutionReport report;
            while (exchange.pop_report(report)) {
                if (client.on_report(report) != ReportStatus::applied) {
                    throw std::runtime_error("Client rejected a simulator report");
                }
                const auto* order = client.find(report.client_order_id);
                std::cout << "t=" << report.timestamp_ns / 1000 << " us  order=" << report.client_order_id
                          << "  " << order_state_name(order->state)
                          << "  filled=" << order->filled_quantity << "  leaves=" << order->leaves_quantity
                          << "  position=" << client.risk().position() << '\n';
            }
        };
        const auto advance = [&](const std::uint64_t time) {
            while (!exchange.advance(time)) { drain(); }
            drain();
        };
        const auto submit = [&](const std::uint64_t id, const Side side, const Quantity quantity) {
            OrderRequest order{};
            order.client_order_id = id;
            order.instrument_id = 77;
            order.side = side;
            order.order_kind = OrderKind::limit;
            order.quantity = quantity;
            order.price_ticks = side == Side::buy ? 100 : 99;
            if (client.submit(order) != SubmitStatus::submitted || !exchange.submit(order)) {
                throw std::runtime_error("Scenario submission failed");
            }
            std::cout << "Submit " << id << ": filled position stays " << client.risk().position()
                      << "; pending buy/sell=" << client.risk().pending_buy() << '/'
                      << client.risk().pending_sell() << '\n';
        };

        std::cout << "Local exchange simulator; all times are virtual, with no network connection.\n"
                     "Scenario 1: partial fills continue while cancellation is in flight.\n";
        submit(1, Side::buy, 10);
        advance(100'000);
        if (!client.request_cancel(1) || !exchange.request_cancel(1)) {
            throw std::runtime_error("Scenario cancellation failed");
        }
        advance(200'000); // Fill at 150 us, cancel the remaining 2 at 200 us.
        if (client.risk().position() != 8 || client.find(1)->state != OrderState::canceled) {
            throw std::runtime_error("Partial-fill cancellation did not reconcile");
        }
        std::cout << "Scenario 2: exchange rejects an order, releasing its reservation.\n";
        submit(2, Side::buy, 10);
        advance(250'000);
        if (client.find(2)->state != OrderState::rejected) {
            throw std::runtime_error("Injected rejection was not applied");
        }
        std::cout << "Scenario 3: sell the filled eight shares, in two partial executions.\n";
        submit(3, Side::sell, 8);
        advance(400'000);
        if (client.risk().position() != 0 ||
            client.risk().outstanding_orders() != 0 || client.risk().pending_notional() != 0) {
            throw std::runtime_error("Scenario final accounting failed");
        }
        std::cout << "Final position: 0; outstanding orders: 0; pending exposure: 0\nStatus: OK\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "Exchange scenario error: " << error.what() << '\n';
        return 1;
    }
}
