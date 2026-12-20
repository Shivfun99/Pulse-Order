#pragma once

#include <array>
#include <algorithm>
#include <limits>
#include <map>
#include <memory>
#include <memory_resource>
#include <optional>
#include <unordered_map>
#include <vector>

#include "pulsebook/replay/itch_decoder.hpp"

namespace pulsebook::replay {

class OrderAllocationResource final : public std::pmr::memory_resource {
public:
  std::uint64_t allocations{}, deallocations{}, allocated_bytes{}, live_bytes{},
      peak_bytes{};

private:
  void *do_allocate(std::size_t bytes, std::size_t alignment) override {
    auto *result = std::pmr::new_delete_resource()->allocate(bytes, alignment);
    ++allocations;
    allocated_bytes += bytes;
    live_bytes += bytes;
    peak_bytes = std::max(peak_bytes, live_bytes);
    return result;
  }
  void do_deallocate(void *pointer, std::size_t bytes,
                     std::size_t alignment) override {
    ++deallocations;
    live_bytes -= bytes;
    std::pmr::new_delete_resource()->deallocate(pointer, bytes, alignment);
  }
  bool
  do_is_equal(const std::pmr::memory_resource &other) const noexcept override {
    return this == &other;
  }
};

struct HistoricalOrder {
  std::uint16_t locate{};
  char side{};
  std::uint32_t price{}, quantity{};
  std::uint64_t previous{}, next{}, priority{};
};
struct HistoricalLevel {
  std::uint64_t quantity{}, head{}, tail{}, count{};
};
struct HistoricalSymbol {
  std::array<char, 8> stock{};
  char trading_state{};
  std::map<std::uint32_t, HistoricalLevel> bids, asks;
  std::uint64_t events{};
};

struct HistoricalCheckpoint {
  struct Symbol { std::uint16_t locate; std::array<char,8> stock; char state; std::uint64_t events; };
  struct Order { std::uint64_t reference; HistoricalOrder value; };
  std::vector<Symbol> symbols;
  std::vector<Order> orders;
  std::uint64_t priority{};
  char session{};
};

// Streaming full-depth displayed book. P/Q/B are reports, never book removals.
// FIFO records only observable displayed priority; it does not model hidden
// orders.
class HistoricalBook {
public:
  explicit HistoricalBook(const bool pooled = false,
                          const std::size_t reserve = 65536)
      : orders_(pooled
                    ? static_cast<std::pmr::memory_resource *>(&pool_)
                    : static_cast<std::pmr::memory_resource *>(&allocation_)) {
    orders_.reserve(reserve);
  }
  [[nodiscard]] const HistoricalOrder *
  find(const std::uint64_t reference) const noexcept {
    const auto found = orders_.find(reference);
    return found == orders_.end() ? nullptr : &found->second;
  }
  [[nodiscard]] const HistoricalSymbol *
  symbol(const unsigned locate) const noexcept {
    return locate < symbols_.size() ? symbols_[locate].get() : nullptr;
  }
  [[nodiscard]] std::size_t active_orders() const noexcept {
    return orders_.size();
  }
  [[nodiscard]] std::size_t instruments() const noexcept {
    return instruments_;
  }
  [[nodiscard]] const auto &orders() const noexcept { return orders_; }
  [[nodiscard]] const auto &symbols() const noexcept { return symbols_; }
  [[nodiscard]] const auto &allocation() const noexcept { return allocation_; }
  [[nodiscard]] std::optional<PriceTicks>
  best_bid(const unsigned locate) const noexcept {
    const auto *state = symbol(locate);
    if (!state || state->bids.empty())
      return std::nullopt;
    return state->bids.rbegin()->first;
  }
  [[nodiscard]] std::optional<PriceTicks>
  best_ask(const unsigned locate) const noexcept {
    const auto *state = symbol(locate);
    if (!state || state->asks.empty())
      return std::nullopt;
    return state->asks.begin()->first;
  }
  [[nodiscard]] std::optional<PriceTicks>
  spread_ticks(const unsigned locate) const noexcept {
    const auto bid = best_bid(locate), ask = best_ask(locate);
    if (!bid || !ask)
      return std::nullopt;
    // A crossed historical state has a signed spread; never underflow uint32.
    return *ask - *bid;
  }

  [[nodiscard]] HistoricalCheckpoint checkpoint() const {
    HistoricalCheckpoint result;
    result.priority=priority_;result.session=session_;
    for (unsigned i=0;i<symbols_.size();++i) if(symbols_[i]) {
      const auto &symbol=*symbols_[i];
      result.symbols.push_back({static_cast<std::uint16_t>(i),symbol.stock,symbol.trading_state,symbol.events});
    }
    result.orders.reserve(orders_.size());
    for (const auto &[id,order]:orders_) result.orders.push_back({id,order});
    std::sort(result.orders.begin(),result.orders.end(),[](const auto &a,const auto &b){return a.value.priority<b.value.priority;});
    return result;
  }
  static std::unique_ptr<HistoricalBook> restore(const HistoricalCheckpoint &data) {
    if(data.symbols.size()>65535 || data.orders.size()>4000000 || data.priority==std::numeric_limits<std::uint64_t>::max())
      throw std::runtime_error("Book checkpoint capacity/priority");
    auto result=std::make_unique<HistoricalBook>(false,std::max<std::size_t>(1,data.orders.size()));
    for(const auto &symbol:data.symbols) {
      if(!symbol.locate || result->symbols_[symbol.locate] || (symbol.state && std::string("HPQT").find(symbol.state)==std::string::npos) || symbol.events>std::numeric_limits<SequenceNumber>::max())
        throw std::runtime_error("Book checkpoint symbol");
      ItchEvent event{};event.type='R';event.locate=symbol.locate;event.stock=symbol.stock;
      result->apply(event);result->symbols_[symbol.locate]->trading_state=symbol.state;
    }
    std::uint64_t previous{};
    for(const auto &item:data.orders) {
      const auto &order=item.value;
      if(!item.reference || !order.locate || !result->symbols_[order.locate] || !order.quantity || !order.price ||
          (order.side!='B' && order.side!='S') || order.priority<=previous || order.priority>data.priority)
        throw std::runtime_error("Book checkpoint order");
      previous=order.priority;
      result->add(item.reference,{order.locate,order.side,order.price,order.quantity,0,0,0});
      result->orders_.at(item.reference).priority=order.priority;
    }
    for(const auto &symbol:data.symbols) result->symbols_[symbol.locate]->events=symbol.events;
    result->priority_=data.priority;result->session_=data.session;
    if(data.session && std::string("OSQMEC").find(data.session)==std::string::npos) throw std::runtime_error("Book checkpoint session");
    result->verify_invariants();return result;
  }

  void apply(const ItchEvent &event) {
    if (event.type == 'S') {
      session_ = event.state;
      return;
    }
    if (event.type == 'R') {
      auto &state = symbols_[event.locate];
      if (state && state->stock != event.stock) {
        throw std::runtime_error("Stock locate reassigned");
      }
      if (!state) {
        state = std::make_unique<HistoricalSymbol>();
        state->stock = event.stock;
        ++instruments_;
      }
      return;
    }
    if (!event.book_event() && event.type != 'H') {
      return;
    }
    auto *state = symbols_[event.locate].get();
    if (!state) {
      throw std::runtime_error("Book event before directory");
    }
    if (event.type == 'H') {
      if (state->stock != event.stock) {
        throw std::runtime_error("Trading-action symbol mismatch");
      }
      state->trading_state = event.state;
      return;
    }
    if (event.type == 'A' || event.type == 'F') {
      if (state->stock != event.stock) {
        throw std::runtime_error("Add symbol/locate mismatch");
      }
      add(event.reference,
          {event.locate, event.side, event.price,
           static_cast<std::uint32_t>(event.quantity), 0, 0, 0});
    } else {
      const auto existing = orders_.find(event.reference);
      if (existing == orders_.end() ||
          existing->second.locate != event.locate) {
        throw std::runtime_error("Unknown/cross-symbol order reference");
      }
      auto &order = existing->second;
      if (event.type == 'U') {
        if (orders_.contains(event.replacement)) {
          throw std::runtime_error("Duplicate replacement reference");
        }
        const auto side = order.side;
        remove(event.reference, order.quantity);
        add(event.replacement,
            {event.locate, side, event.price,
             static_cast<std::uint32_t>(event.quantity), 0, 0, 0});
      } else {
        remove(event.reference,
               event.type == 'D' ? order.quantity : event.quantity);
      }
    }
    ++state->events;
  }

  [[nodiscard]] BookSnapshot
  snapshot(const std::uint16_t locate, const std::uint64_t timestamp,
           const InstrumentId instrument = 77) const {
    BookSnapshot result{};
    const auto *state = symbol(locate);
    if (!state) {
      throw std::runtime_error("Snapshot without directory");
    }
    if (state->events > std::numeric_limits<SequenceNumber>::max()) {
      throw std::overflow_error("Engine sequence exhausted");
    }
    result.instrument_id = instrument;
    result.sequence_number = state->events;
    result.exchange_timestamp_ns = timestamp;
    unsigned index{};
    for (auto it = state->bids.rbegin();
         it != state->bids.rend() && index < kVisibleDepth; ++it) {
      result.bids[index++] = level(it->first, it->second.quantity);
    }
    index = 0;
    for (const auto &[price, value] : state->asks) {
      if (index == kVisibleDepth) {
        break;
      }
      result.asks[index++] = level(price, value.quantity);
    }
    return result;
  }

  void verify_invariants() const {
    std::size_t visited{};
    for (const auto &state : symbols_) {
      if (!state) {
        continue;
      }
      for (const auto *levels : {&state->bids, &state->asks}) {
        for (const auto &[price, value] : *levels) {
          std::uint64_t id = value.head, previous{}, quantity{}, count{},
                        priority{};
          while (id) {
            const auto *order = find(id);
            if (!order || order->price != price ||
                order->previous != previous || order->priority <= priority ||
                !order->quantity || ++count > orders_.size()) {
              throw std::runtime_error("Historical FIFO invariant failed");
            }
            const auto *owner = symbol(order->locate);
            if (owner != state.get() ||
                (levels == &state->bids ? order->side != 'B'
                                        : order->side != 'S')) {
              throw std::runtime_error("Historical level ownership mismatch");
            }
            quantity += order->quantity;
            previous = id;
            priority = order->priority;
            id = order->next;
          }
          if (quantity != value.quantity || count != value.count ||
              previous != value.tail || !count) {
            throw std::runtime_error("Historical aggregate invariant failed");
          }
          visited += count;
        }
      }
    }
    if (visited != orders_.size()) {
      throw std::runtime_error("Orphan historical order");
    }
  }

private:
  static BookLevel level(const std::uint32_t price,
                         const std::uint64_t quantity) {
    if (quantity > std::numeric_limits<Quantity>::max()) {
      throw std::overflow_error("Top-five quantity overflow");
    }
    return {price, static_cast<Quantity>(quantity), true};
  }
  void add(const std::uint64_t reference, HistoricalOrder order) {
    if (orders_.contains(reference)) {
      throw std::runtime_error("Duplicate historical order");
    }
    auto &state = *symbols_[order.locate];
    auto &value = (order.side == 'B' ? state.bids : state.asks)[order.price];
    if (value.quantity >
        std::numeric_limits<std::uint64_t>::max() - order.quantity) {
      throw std::overflow_error("Depth overflow");
    }
    order.previous = value.tail;
    order.priority = ++priority_;
    orders_.emplace(reference, order);
    if (value.tail) {
      orders_.at(value.tail).next = reference;
    } else {
      value.head = reference;
    }
    value.tail = reference;
    value.quantity += order.quantity;
    ++value.count;
  }
  void remove(const std::uint64_t reference, const std::uint64_t quantity) {
    auto &order = orders_.at(reference);
    if (!quantity || quantity > order.quantity) {
      throw std::runtime_error("Historical reduction exceeds leaves");
    }
    auto &state = *symbols_[order.locate];
    auto &levels = order.side == 'B' ? state.bids : state.asks;
    auto found = levels.find(order.price);
    if (found == levels.end() || found->second.quantity < quantity) {
      throw std::runtime_error("Missing historical price level");
    }
    auto &value = found->second;
    value.quantity -= quantity;
    order.quantity -= quantity;
    if (!order.quantity) {
      if (order.previous) {
        orders_.at(order.previous).next = order.next;
      } else {
        value.head = order.next;
      }
      if (order.next) {
        orders_.at(order.next).previous = order.previous;
      } else {
        value.tail = order.previous;
      }
      --value.count;
      orders_.erase(reference);
      if (!value.count) {
        levels.erase(found);
      }
    }
  }
  OrderAllocationResource allocation_;
  std::pmr::unsynchronized_pool_resource pool_{&allocation_};
  std::pmr::unordered_map<std::uint64_t, HistoricalOrder> orders_;
  std::array<std::unique_ptr<HistoricalSymbol>, 65536> symbols_{};
  std::uint64_t priority_{};
  std::size_t instruments_{};
  char session_{};
};
} // namespace pulsebook::replay
