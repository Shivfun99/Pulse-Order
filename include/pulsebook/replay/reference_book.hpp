#pragma once

#include <map>
#include <tuple>

#include "pulsebook/replay/historical_book.hpp"

namespace pulsebook::replay {

// Deliberately separate mutation algorithm: ordered order index and aggregate
// (locate, side, price) index, with no intrusive links or pooled allocator.
class ReferenceBook {
  struct Order {
    std::uint16_t locate{};
    char side{};
    std::uint32_t price{}, quantity{};
    std::uint64_t priority{};
  };
  using Key = std::tuple<std::uint16_t, char, std::uint32_t>;

public:
  static ReferenceBook restore(const HistoricalCheckpoint &data) {
    ReferenceBook result;
    for(const auto &symbol:data.symbols) if(!result.stocks_.emplace(symbol.locate,symbol.stock).second) throw std::runtime_error("Reference duplicate checkpoint symbol");
    for(const auto &item:data.orders) {
      const auto &order=item.value;
      if(!result.stocks_.contains(order.locate)) throw std::runtime_error("Reference checkpoint missing symbol");
      result.insert(item.reference,{order.locate,order.side,order.price,order.quantity,order.priority});
    }
    result.priority_=data.priority;return result;
  }
  void apply(const ItchEvent &event) {
    if (event.type == 'R') {
      const auto [it, inserted] = stocks_.emplace(event.locate, event.stock);
      if (!inserted && it->second != event.stock) {
        throw std::runtime_error("Reference directory conflict");
      }
      return;
    }
    if (!event.book_event()) {
      return;
    }
    if (!stocks_.contains(event.locate)) {
      throw std::runtime_error("Reference missing directory");
    }
    if (event.type == 'A' || event.type == 'F') {
      insert(event.reference,
             {event.locate, event.side, event.price,
              static_cast<std::uint32_t>(event.quantity), ++priority_});
    } else {
      auto it = orders_.find(event.reference);
      if (it == orders_.end() || it->second.locate != event.locate) {
        throw std::runtime_error("Reference missing order");
      }
      const auto old = it->second;
      if (event.type == 'U' && orders_.contains(event.replacement)) {
        throw std::runtime_error("Reference duplicate replace");
      }
      const auto amount = event.type == 'U' || event.type == 'D'
                              ? old.quantity
                              : event.quantity;
      if (!amount || amount > old.quantity) {
        throw std::runtime_error("Reference excessive reduction");
      }
      const Key key{old.locate, old.side, old.price};
      auto level = levels_.find(key);
      if (level == levels_.end() || level->second < amount) {
        throw std::runtime_error("Reference aggregate mismatch");
      }
      level->second -= amount;
      if (!level->second) {
        levels_.erase(level);
      }
      it->second.quantity -= amount;
      if (!it->second.quantity) {
        orders_.erase(it);
      }
      if (event.type == 'U') {
        insert(event.replacement,
               {old.locate, old.side, event.price,
                static_cast<std::uint32_t>(event.quantity), ++priority_});
      }
    }
  }

  void compare(const HistoricalBook &actual) const {
    if (orders_.size() != actual.active_orders() ||
        stocks_.size() != actual.instruments()) {
      throw std::runtime_error("Reference order/instrument count differs");
    }
    std::map<Key, std::uint64_t> rebuilt;
    for (const auto &[id, order] : orders_) {
      const auto *found = actual.find(id);
      if (!found || found->locate != order.locate ||
          found->side != order.side || found->price != order.price ||
          found->quantity != order.quantity ||
          found->priority != order.priority) {
        throw std::runtime_error("Reference order contents differ");
      }
      rebuilt[{order.locate, order.side, order.price}] += order.quantity;
    }
    if (rebuilt != levels_) {
      throw std::runtime_error("Reference internal aggregate mismatch");
    }
    std::size_t count{};
    for (const auto &[locate, stock] : stocks_) {
      const auto *state = actual.symbol(locate);
      if (!state || state->stock != stock) {
        throw std::runtime_error("Reference stock differs");
      }
      for (const auto *levels : {&state->bids, &state->asks}) {
        const char side = levels == &state->bids ? 'B' : 'S';
        for (const auto &[price, level] : *levels) {
          const auto found = levels_.find({locate, side, price});
          if (found == levels_.end() || found->second != level.quantity) {
            throw std::runtime_error("Reference depth differs");
          }
          ++count;
        }
      }
    }
    if (count != levels_.size()) {
      throw std::runtime_error("Reference price-level count differs");
    }
    actual.verify_invariants();
  }

private:
  void insert(const std::uint64_t id, const Order &order) {
    if (!orders_.emplace(id, order).second) {
      throw std::runtime_error("Reference duplicate order");
    }
    levels_[{order.locate, order.side, order.price}] += order.quantity;
  }
  std::map<std::uint64_t, Order> orders_;
  std::map<Key, std::uint64_t> levels_;
  std::map<std::uint16_t, std::array<char, 8>> stocks_;
  std::uint64_t priority_{};
};
} // namespace pulsebook::replay
