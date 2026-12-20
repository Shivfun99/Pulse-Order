#pragma once

#include <array>
#include <limits>
#include <memory>

#include "pulsebook/order/order_manager.hpp"
#include "pulsebook/replay/historical_book.hpp"
#include "pulsebook/strategy/imbalance_strategy.hpp"
#include "pulsebook/wire/order_packet.hpp"

namespace pulsebook::replay {

enum class PipelineStage : unsigned {
  historical_book,
  snapshot,
  strategy,
  risk,
  encoding
};
struct NoTrace {
  void mark(PipelineStage) const noexcept {}
};
struct PipelineResult {
  bool book_event{}, order{}, rejected{}, suppressed{};
  OrderRequest request{};
  wire::WireMessage encoded{};
};
struct PipelineInstrument {
  FixedL2Book visible;
  ImbalanceStrategy strategy;
  OrderManager<64> orders{RiskLimits{
      100, 1'000'000'000, std::numeric_limits<std::uint64_t>::max(), 64}};
  std::uint64_t next_id{1};
};

// Uses the existing production-facing strategy/risk/lifecycle and wire codecs.
// Historical input reconstructs a book; benchmark fills are explicit and
// outside the raw-message-to-encoded-order interval, not assertions of
// historical fills.
class TradingPipeline {
public:
  explicit TradingPipeline(const bool pooled = false,
                           const std::size_t reserve = 65536)
      : book(pooled, reserve) {}
  template <class Trace = NoTrace>
  PipelineResult process(const ItchEvent &event, Trace trace = {}) {
    PipelineResult result{};
    book.apply(event);
    trace.mark(PipelineStage::historical_book);
    if (event.type == 'S') {
      session_ = event.state;
    }
    if (!event.book_event()) {
      return result;
    }
    result.book_event = true;
    auto &instrument = instruments_[event.locate];
    if (!instrument) {
      instrument = std::make_unique<PipelineInstrument>();
    }
    const auto snapshot =
        book.snapshot(event.locate, event.timestamp, event.locate);
    if (!instrument->visible.replace(snapshot)) {
      throw std::runtime_error("Invalid reconstructed snapshot");
    }
    trace.mark(PipelineStage::snapshot);
    // Trading Action T and regular-market session Q are required to trade.
    if (session_ != 'Q' || book.symbol(event.locate)->trading_state != 'T') {
      result.suppressed = true;
      trace.mark(PipelineStage::strategy);
      return result;
    }
    const auto decision = instrument->strategy.evaluate(instrument->visible);
    trace.mark(PipelineStage::strategy);
    if (decision.signal == Signal::no_signal) {
      return result;
    }
    auto &order = result.request;
    order = {instrument->next_id,
             decision.limit_price_ticks,
             decision.quantity,
             event.locate,
             snapshot.sequence_number,
             decision.signal == Signal::buy ? Side::buy : Side::sell,
             OrderKind::limit,
             0};
    const auto submission = instrument->orders.submit(order);
    trace.mark(PipelineStage::risk);
    if (submission != SubmitStatus::submitted) {
      result.rejected = true;
      return result;
    }
    ++instrument->next_id;
    wire::OutboundOrderMessage message{};
    message.sequence_number = snapshot.sequence_number;
    message.client_order_id = order.client_order_id;
    message.instrument_id = order.instrument_id;
    message.price_ticks = order.price_ticks;
    message.quantity = order.quantity;
    message.side = order.side == Side::buy ? wire::Side::buy : wire::Side::sell;
    if (!wire::encode_order(message, result.encoded)) {
      throw std::runtime_error("Order encoding failed");
    }
    // Preserve the actual ready-to-send bytes before the stage's timer
    // boundary, including in offline benchmarks where there is no physical TX
    // consumer.
    asm volatile("" : : "m"(result.encoded) : "memory");
    trace.mark(PipelineStage::encoding);
    result.order = true;
    return result;
  }
  void synthetic_fill(const PipelineResult &result) {
    if (!result.order) {
      return;
    }
    auto &orders = instruments_[result.request.instrument_id]->orders;
    const auto id = result.request.client_order_id;
    if (orders.on_report({id, 1, ReportType::accepted}) !=
            ReportStatus::applied ||
        orders.on_report({id, 2, ReportType::fill, result.request.quantity,
                          result.request.price_ticks}) !=
            ReportStatus::applied) {
      throw std::runtime_error("Benchmark synthetic fill failed");
    }
  }
  HistoricalBook book;

private:
  std::array<std::unique_ptr<PipelineInstrument>, 65536> instruments_{};
  char session_{};
};
} // namespace pulsebook::replay
