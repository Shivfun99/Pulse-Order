#include <cassert>
#include <limits>

#include "pulsebook/order/order_manager.hpp"

using namespace pulsebook;

OrderRequest order(const std::uint64_t id, const Side side = Side::buy,
                   const Quantity quantity = 10, const PriceTicks price = 100) {
    OrderRequest request{};
    request.client_order_id = id;
    request.instrument_id = 77;
    request.side = side;
    request.quantity = quantity;
    request.price_ticks = price;
    request.order_kind = OrderKind::limit;
    return request;
}

int main() {
    // Executions can beat an acknowledgement; a late ACK must not revive a
    // terminal order or release/reserve the same exposure twice.
    OrderManager<2> early_fill;
    assert(early_fill.submit(order(1)) == SubmitStatus::submitted);
    assert(early_fill.on_report({1, 1, ReportType::fill, 4, 100}) == ReportStatus::applied);
    assert(early_fill.find(1)->state == OrderState::partially_filled);
    assert(early_fill.on_report({1, 2, ReportType::accepted}) == ReportStatus::applied);
    assert(early_fill.find(1)->state == OrderState::partially_filled);
    assert(early_fill.risk().position() == 4 && early_fill.risk().pending_buy() == 6);
    assert(early_fill.submit(order(2)) == SubmitStatus::submitted);
    assert(early_fill.on_report({2, 1, ReportType::fill, 10, 100}) == ReportStatus::applied);
    assert(early_fill.on_report({2, 2, ReportType::accepted}) == ReportStatus::applied);
    assert(early_fill.find(2)->state == OrderState::filled);
    assert(early_fill.risk().outstanding_orders() == 1 && early_fill.risk().position() == 14);
    OrderManager<2> client;
    assert(client.submit(order(1)) == SubmitStatus::submitted);
    assert(client.risk().position() == 0);
    assert(client.risk().pending_buy() == 10);
    assert(client.risk().pending_notional() == 1000);
    assert(client.submit(order(1)) == SubmitStatus::invalid_id);
    assert(client.on_report({1, 1, ReportType::accepted}) == ReportStatus::applied);
    assert(client.risk().outstanding_orders() == 1); // ACK is not a fill.
    assert(client.risk().pending_buy() == 10);
    assert(client.on_report({1, 1, ReportType::accepted}) == ReportStatus::duplicate);
    assert(client.on_report({1, 2, ReportType::fill, 11, 100}) == ReportStatus::invalid);
    assert(client.on_report({1, 2, ReportType::fill, 4, 101}) == ReportStatus::invalid);
    assert(client.on_report({1, 2, ReportType::fill, 4, 99}) == ReportStatus::applied);
    assert(client.risk().position() == 4 && client.risk().pending_buy() == 6);
    assert(client.risk().pending_notional() == 600);
    assert(client.on_report({1, 1, ReportType::accepted}) == ReportStatus::stale);
    assert(client.request_cancel(1));
    assert(!client.request_cancel(1));
    assert(client.risk().pending_buy() == 6); // Cancel request releases nothing.
    assert(client.on_report({1, 3, ReportType::fill, 4, 100}) == ReportStatus::applied);
    assert(client.find(1)->state == OrderState::pending_cancel);
    assert(client.on_report({1, 4, ReportType::canceled}) == ReportStatus::applied);
    assert(client.risk().position() == 8 && client.risk().pending_buy() == 0);
    assert(client.risk().pending_notional() == 0 && client.risk().outstanding_orders() == 0);
    assert(client.on_report({1, 5, ReportType::fill, 1, 100}) == ReportStatus::invalid);

    assert(client.submit(order(2)) == SubmitStatus::submitted);
    assert(client.request_cancel(2)); // Cancellation before acceptance.
    assert(client.on_report({2, 6, ReportType::rejected}) == ReportStatus::applied);
    assert(!client.find(2)->cancel_requested && client.risk().position() == 8);
    assert(client.submit(order(3, Side::sell, 8)) == SubmitStatus::submitted);
    assert(client.on_report({3, 7, ReportType::accepted}) == ReportStatus::applied);
    assert(client.request_cancel(3));
    assert(client.on_report({3, 8, ReportType::fill, 8, 100}) == ReportStatus::applied);
    assert(client.find(3)->state == OrderState::filled && client.find(3)->cancel_requested);
    assert(client.risk().position() == 0 && client.risk().outstanding_orders() == 0);
    assert(client.on_report({3, 9, ReportType::cancel_rejected}) == ReportStatus::applied);
    assert(!client.find(3)->cancel_requested);
    assert(client.on_report({99, 1, ReportType::accepted}) == ReportStatus::unknown_order);

    // Each side must be safe if it fills before all opposite pending orders.
    RiskLimits limits;
    limits.max_absolute_position = 10;
    OrderManager<4> bounded(limits);
    assert(bounded.submit(order(1)) == SubmitStatus::submitted);
    assert(bounded.submit(order(2, Side::sell)) == SubmitStatus::submitted);
    assert(bounded.submit(order(3, Side::buy, 1)) == SubmitStatus::risk_rejected);
    assert(bounded.submit(order(3, Side::sell, 1)) == SubmitStatus::risk_rejected);
    assert(bounded.on_report({1, 1, ReportType::accepted}) == ReportStatus::applied);
    assert(bounded.on_report({1, 2, ReportType::fill, 10, 100}) == ReportStatus::applied);
    assert(bounded.risk().position() == 10 && bounded.risk().pending_sell() == 10);
    bounded.set_kill_switch(true);
    assert(bounded.submit(order(3)) == SubmitStatus::risk_rejected);
    // Kill switch blocks submissions but not reconciliation of existing orders.
    assert(bounded.on_report({2, 3, ReportType::rejected}) == ReportStatus::applied);

    limits.max_absolute_position = std::numeric_limits<std::int64_t>::max();
    limits.max_notional_ticks = std::numeric_limits<std::uint64_t>::max();
    OrderManager<2> overflow(limits);
    const auto large_price = std::numeric_limits<std::int64_t>::max();
    assert(overflow.submit(order(1, Side::buy, 2, large_price)) == SubmitStatus::submitted);
    assert(overflow.submit(order(2, Side::sell, 1, large_price)) == SubmitStatus::risk_rejected);
    assert(overflow.risk().pending_notional() == std::numeric_limits<std::uint64_t>::max() - 1);
    assert(overflow.on_report({1, 1, ReportType::rejected}) == ReportStatus::applied);

    OrderManager<1> capacity;
    assert(capacity.submit(order(1)) == SubmitStatus::submitted);
    assert(capacity.submit(order(2)) == SubmitStatus::capacity_full);
    assert(capacity.on_report({1, 1, ReportType::rejected}) == ReportStatus::applied);
    assert(capacity.submit(order(2)) == SubmitStatus::submitted);
    assert(capacity.on_report({1, 2, ReportType::accepted}) == ReportStatus::unknown_order);
    assert(capacity.on_report({2, 0, ReportType::accepted}) == ReportStatus::invalid);

    // A filled order still needs its slot while a cancel response is in flight.
    OrderManager<1> cancel_race;
    assert(cancel_race.submit(order(1)) == SubmitStatus::submitted);
    assert(cancel_race.on_report({1, 1, ReportType::accepted}) == ReportStatus::applied);
    assert(cancel_race.request_cancel(1));
    assert(cancel_race.on_report({1, 2, ReportType::fill, 10, 100}) == ReportStatus::applied);
    assert(cancel_race.submit(order(2)) == SubmitStatus::capacity_full);
    assert(cancel_race.on_report({1, 3, ReportType::cancel_rejected}) == ReportStatus::applied);
    assert(cancel_race.submit(order(2)) == SubmitStatus::submitted);

    OrderManager<1> retry_cancel;
    assert(retry_cancel.submit(order(1, Side::sell)) == SubmitStatus::submitted);
    assert(retry_cancel.on_report({1, 1, ReportType::accepted}) == ReportStatus::applied);
    assert(retry_cancel.on_report({1, 2, ReportType::fill, 4, 99}) == ReportStatus::invalid);
    assert(retry_cancel.on_report({1, 2, ReportType::fill, 4, 101}) == ReportStatus::applied);
    assert(retry_cancel.request_cancel(1));
    assert(retry_cancel.on_report({1, 3, ReportType::cancel_rejected}) == ReportStatus::applied);
    assert(retry_cancel.find(1)->state == OrderState::partially_filled);
    assert(retry_cancel.risk().pending_sell() == 6 && retry_cancel.risk().position() == -4);
    assert(retry_cancel.request_cancel(1));
    assert(retry_cancel.on_report({1, 4, ReportType::canceled}) == ReportStatus::applied);
    assert(retry_cancel.risk().outstanding_orders() == 0 && retry_cancel.risk().position() == -4);
}
