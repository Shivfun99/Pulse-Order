#include <cassert>
#include <map>
#include <random>
#include <vector>

#include "pulsebook/replay/reference_book.hpp"
#include "pulsebook/replay/trading_pipeline.hpp"

using namespace pulsebook;
using namespace pulsebook::replay;

ItchEvent directory(const unsigned locate) {
  ItchEvent event{};
  event.type = 'R';
  event.locate = locate;
  event.stock.fill(' ');
  event.stock[0] = 'A';
  event.stock[1] = static_cast<char>('A' + locate);
  return event;
}
ItchEvent add(const unsigned locate, const std::uint64_t id, const char side,
              const unsigned price, const unsigned quantity) {
  auto event = directory(locate);
  event.type = 'A';
  event.reference = id;
  event.side = side;
  event.price = price;
  event.quantity = quantity;
  return event;
}
template <class F> void throws(F f) {
  bool failed = false;
  try {
    f();
  } catch (const std::exception &) {
    failed = true;
  }
  assert(failed);
}

int main() {
  auto quotes = std::make_unique<HistoricalBook>();
  assert(!quotes->spread_ticks(1));
  quotes->apply(directory(1));
  assert(!quotes->best_bid(1) && !quotes->best_ask(1));
  quotes->apply(add(1, 1, 'B', 100, 10));
  assert(quotes->best_bid(1) == 100 && !quotes->spread_ticks(1));
  quotes->apply(add(1, 2, 'S', 101, 10));
  assert(quotes->best_ask(1) == 101 && quotes->spread_ticks(1) == 1);
  quotes->apply(add(1, 3, 'B', 102, 10));
  assert(quotes->spread_ticks(1) == -1);
  quotes->verify_invariants();
  for (const bool pooled : {false, true}) {
    auto book = std::make_unique<HistoricalBook>(pooled);
    ReferenceBook reference;
    for (unsigned i = 1; i <= 3; ++i) {
      book->apply(directory(i));
      reference.apply(directory(i));
    }
    std::map<std::uint64_t, ItchEvent> active;
    std::mt19937 rng(7245);
    std::uint64_t id{};
    for (unsigned i = 0; i < 20000; ++i) {
      ItchEvent event;
      if (active.empty() || rng() % 3 == 0) {
        event = add(1 + rng() % 3, ++id, rng() % 2 ? 'B' : 'S',
                    100 + rng() % 20, 1 + rng() % 100);
        active.emplace(id, event);
      } else {
        auto it = active.begin();
        std::advance(it, rng() % active.size());
        event = it->second;
        const auto choice = rng() % 6;
        if (choice == 0) {
          event.type = 'D';
          active.erase(it);
        } else if (choice == 1) {
          event.type = 'U';
          event.replacement = ++id;
          event.price = 100 + rng() % 20;
          event.quantity = 1 + rng() % 100;
          active.erase(it);
          auto replacement = event;
          replacement.reference = id;
          active.emplace(id, replacement);
        } else {
          event.type = choice == 2 ? 'X' : choice == 3 ? 'E' : 'C';
          event.quantity = 1 + rng() % it->second.quantity;
          it->second.quantity -= event.quantity;
          if (!it->second.quantity)
            active.erase(it);
        }
      }
      book->apply(event);
      reference.apply(event);
      if (i % 100 == 0)
        reference.compare(*book);
    }
    reference.compare(*book);
  }
  auto fifo = std::make_unique<HistoricalBook>();
  fifo->apply(directory(1));
  fifo->apply(add(1, 1, 'B', 100, 10));
  fifo->apply(add(1, 2, 'B', 100, 10));
  auto event = add(1, 1, 'B', 100, 5);
  event.type = 'X';
  fifo->apply(event);
  assert(fifo->symbol(1)->bids.at(100).head == 1);
  event.type = 'U';
  event.replacement = 3;
  fifo->apply(event);
  assert(fifo->symbol(1)->bids.at(100).head == 2);
  assert(fifo->symbol(1)->bids.at(100).tail == 3);
  fifo->verify_invariants();
  event.type = 'D';
  event.reference = 999;
  throws([&] { fifo->apply(event); });
  event.type = 'Q';
  fifo->apply(event);
  assert(fifo->active_orders() == 2);
  event.type = 'D';
  event.reference = 2;
  event.locate = 2;
  throws([&] { fifo->apply(event); });

  auto pipeline = std::make_unique<TradingPipeline>();
  (void)pipeline->process(directory(1));
  for (unsigned i = 0; i < 5; ++i) {
    auto a = add(1, i + 1, 'B', 100 - i, 1000);
    (void)pipeline->process(a);
    a = add(1, i + 11, 'S', 101 + i, 10);
    assert(!pipeline->process(a).order);
  }
  event = {};
  event.type = 'S';
  event.state = 'Q';
  (void)pipeline->process(event);
  event = directory(1);
  event.type = 'H';
  event.state = 'T';
  (void)pipeline->process(event);
  event = add(1, 99, 'B', 100, 1000);
  const auto result = pipeline->process(event);
  assert(result.order);
  assert(result.request.price_ticks == 101);
  assert(result.request.quantity == 10);
  wire::OutboundOrderMessage decoded{};
  assert(wire::decode_order(result.encoded, decoded) ==
         wire::DecodeError::none);
  assert(decoded.price_ticks == 101 && decoded.instrument_id == 1);
  pipeline->synthetic_fill(result);
  event = directory(1);
  event.type = 'H';
  event.state = 'H';
  (void)pipeline->process(event);
  event = add(1, 100, 'B', 100, 1000);
  assert(pipeline->process(event).suppressed);

  std::array<std::byte, 36> raw{};
  raw[0] = std::byte{'A'};
  wire::store_be16(raw, 1, 1);
  wire::store_be64(raw, 11, 1);
  raw[19] = std::byte{'B'};
  wire::store_be32(raw, 20, 100);
  wire::store_be32(raw, 32, 10000);
  for (unsigned i = 24; i < 32; ++i) {
    raw[i] = std::byte{' '};
  }
  raw[24] = std::byte{'A'};
  ItchEvent output{};
  assert(decode_itch(raw, output));
  assert(output.quantity == 100 && output.price == 10000);
  for (unsigned n = 0; n < raw.size(); ++n)
    throws([&] {
      (void)decode_itch(std::span<const std::byte>(raw).first(n), output);
    });
  raw[19] = std::byte{'?'};
  throws([&] { (void)decode_itch(raw, output); });
}
