#include <cassert>

#include "pulsebook/engine/trading_engine.hpp"
#include "pulsebook/bench/benchmark_support.hpp"

using namespace pulsebook;

BookSnapshot balanced_snapshot() {
    BookSnapshot snapshot{};
    snapshot.instrument_id = 77;
    snapshot.sequence_number = 123;
    for (std::size_t i = 0; i < kVisibleDepth; ++i) {
        snapshot.bids[i] = {100 - static_cast<PriceTicks>(i), 10, true};
        snapshot.asks[i] = {101 + static_cast<PriceTicks>(i), 10, true};
    }
    return snapshot;
}

int main() {
    TradingEngine<> engine;
    auto snapshot = balanced_snapshot();
    assert(engine.on_book_snapshot(snapshot).status == EngineStatus::no_order);

    // Both sides change together: no transient imbalance may emit an order.
    snapshot.bids[0].quantity = 1000;
    snapshot.asks[0].quantity = 1000;
    assert(engine.on_book_snapshot(snapshot).status == EngineStatus::no_order);
    OrderRequest order{};
    assert(!engine.pop_order(order));
    assert(engine.book().total_bid_quantity() == 1040);
    assert(engine.book().total_ask_quantity() == 1040);

    snapshot.asks[0].quantity = 10;
    assert(engine.on_book_snapshot(snapshot).status == EngineStatus::order_emitted);
    assert(engine.pop_order(order));
    assert(order.side == Side::buy);
    assert(order.price_ticks == 101);
    assert(order.source_sequence == 123);
    assert(pulsebook::bench::fill_benchmark_order(engine, order));

    snapshot = balanced_snapshot();
    snapshot.asks[0].quantity = 1000;
    assert(engine.on_book_snapshot(snapshot).status == EngineStatus::order_emitted);
    assert(engine.pop_order(order));
    assert(order.side == Side::sell);
    assert(order.price_ticks == 100);
    assert(pulsebook::bench::fill_benchmark_order(engine, order));

    // Validate the entire snapshot before mutating either side.
    auto invalid = balanced_snapshot();
    invalid.bids[0].price_ticks = 500;
    invalid.asks[1].price_ticks = invalid.asks[0].price_ticks;
    assert(engine.on_book_snapshot(invalid).status == EngineStatus::invalid_update);
    assert(engine.book().best_bid() == 100);
    assert(engine.book().total_ask_quantity() == 1040);

    invalid = balanced_snapshot();
    invalid.instrument_id = 99;
    assert(engine.on_book_snapshot(invalid).status == EngineStatus::invalid_update);
    invalid = balanced_snapshot();
    invalid.bids[1] = {};
    assert(engine.on_book_snapshot(invalid).status == EngineStatus::invalid_update);
    invalid = balanced_snapshot();
    invalid.bids[0].quantity = 0;
    assert(engine.on_book_snapshot(invalid).status == EngineStatus::invalid_update);
    invalid = balanced_snapshot();
    invalid.bids[0].price_ticks = -1;
    assert(engine.on_book_snapshot(invalid).status == EngineStatus::invalid_update);

    // Empty/partial snapshots clear stale levels without inventing liquidity.
    snapshot = {};
    snapshot.instrument_id = 77;
    snapshot.bids[0] = {90, 30, true};
    assert(engine.on_book_snapshot(snapshot).status == EngineStatus::no_order);
    assert(!engine.book().has_complete_visible_depth());
    assert(engine.book().best_bid() == 90);
    assert(!engine.book().best_ask());
    snapshot.bids = {};
    assert(engine.on_book_snapshot(snapshot).status == EngineStatus::no_order);
    assert(!engine.book().best_bid());

    EngineConfig config{};
    config.risk.max_order_quantity = 1;
    TradingEngine<> restricted(config);
    snapshot = balanced_snapshot();
    snapshot.bids[0].quantity = 1000;
    assert(restricted.on_book_snapshot(snapshot).status == EngineStatus::risk_rejected);
    assert(!restricted.pop_order(order));

    TradingEngine<1> bounded;
    assert(bounded.on_book_snapshot(snapshot).status == EngineStatus::order_emitted);
    const auto position = bounded.risk().position();
    assert(bounded.on_book_snapshot(snapshot).status == EngineStatus::outbox_full);
    assert(bounded.risk().position() == position);
}
