#include "pulsebook/sim/price_time_exchange.hpp"
#include <cassert>
#include <random>
#include <vector>
using namespace pulsebook;
using namespace pulsebook::sim;

template <std::size_t N>
std::vector<VenueReport> drain(PriceTimeExchange<N> &venue) {
  std::vector<VenueReport> result;
  VenueReport report;
  while (venue.pop(report)) {
    result.push_back(report);
  }
  return result;
}
int main() {
  PriceTimeExchange<16> venue;
  assert(venue.submit({1, 77, Side::sell, VenueKind::limit, 101, 5}));
  assert(!venue.submit({2, 77, Side::sell, VenueKind::limit, 101,
                        10})); // Backpressure before mutation.
  assert(venue.active() == 1);
  drain(venue);
  assert(venue.submit({2, 77, Side::sell, VenueKind::limit, 101, 10}));
  drain(venue);
  assert(venue.submit({3, 77, Side::sell, VenueKind::limit, 100, 4}));
  drain(venue);
  assert(venue.submit({4, 77, Side::buy, VenueKind::market, 0, 12}));
  const auto reports = drain(venue);
  assert(reports.size() == 7);
  assert(reports[1].contra == 3 && reports[1].price == 100 &&
         reports[1].quantity == 4);
  assert(reports[3].contra == 1 && reports[3].quantity == 5);
  assert(reports[5].contra == 2 && reports[5].quantity == 3);
  assert(venue.find(2)->quantity == 7);
  assert(venue.replace(2, {5, 77, Side::sell, VenueKind::limit, 101, 7}));
  assert(drain(venue)[0].kind == VenueReportKind::replaced);
  assert(!venue.find(2));
  assert(venue.submit({6, 77, Side::sell, VenueKind::limit, 101, 8}));
  drain(venue);
  assert(venue.replace(5, {7, 77, Side::sell, VenueKind::limit, 101, 7}));
  drain(venue);
  assert(venue.submit({8, 77, Side::buy, VenueKind::limit, 101, 10}));
  const auto fills = drain(venue);
  assert(fills[1].contra == 6 && fills[1].quantity == 8);
  assert(fills[3].contra == 7 && fills[3].quantity == 2);
  assert(venue.cancel(7));
  assert(drain(venue)[0].kind == VenueReportKind::canceled);
  assert(venue.active() == 0);
  assert(venue.submit({9, 77, Side::buy, VenueKind::market, 0, 5}));
  auto empty = drain(venue);
  assert(empty.size() == 2 && empty[1].kind == VenueReportKind::canceled);
  assert(venue.submit({9, 77, Side::buy, VenueKind::limit, 100, 5}));
  assert(drain(venue)[0].kind == VenueReportKind::rejected);
  assert(venue.submit({10, 77, Side::buy, VenueKind::limit, -1, 5}));
  assert(drain(venue)[0].kind == VenueReportKind::rejected);
  PriceTimeExchange<2> full;
  assert(full.submit({1, 77, Side::sell, VenueKind::limit, 100, 1}));
  drain(full);
  assert(full.submit({2, 77, Side::sell, VenueKind::limit, 100, 1}));
  drain(full);
  assert(full.submit({3, 77, Side::buy, VenueKind::market, 0, 2}));
  assert(drain(full).size() == 5);
  assert(full.active() == 0);

  PriceTimeExchange<2> full_limit;
  assert(full_limit.submit({1, 77, Side::sell, VenueKind::limit, 100, 1}));
  drain(full_limit);
  assert(full_limit.submit({2, 77, Side::sell, VenueKind::limit, 100, 1}));
  drain(full_limit);
  assert(full_limit.submit({3, 77, Side::buy, VenueKind::limit, 100, 3}));
  const auto full_limit_reports = drain(full_limit);
  assert(full_limit_reports.size() == 5);
  assert(full_limit_reports.front().kind == VenueReportKind::acknowledged);
  assert(full_limit.active() == 1 && full_limit.find(3)->quantity == 1);

  // Independent linear reference selects best price then arrival ordinal.
  struct Ref {
    VenueOrder order;
    unsigned priority;
  };
  std::vector<Ref> reference;
  PriceTimeExchange<128> randomized;
  std::mt19937 rng(19);
  unsigned priority{};
  for (std::uint64_t id = 1; id <= 20000; ++id) {
    VenueOrder incoming{id,
                        77,
                        rng() % 2 ? Side::buy : Side::sell,
                        VenueKind::limit,
                        95 + static_cast<PriceTicks>(rng() % 11),
                        static_cast<Quantity>(1 + rng() % 10)};
    const auto original = incoming;
    if (reference.size() == 128) {
      const auto canceled = reference.back().order.id;
      assert(randomized.cancel(canceled));
      drain(randomized);
      reference.pop_back();
    }
    std::vector<VenueReport> expected;
    while (incoming.quantity) {
      auto best = reference.end();
      for (auto it = reference.begin(); it != reference.end(); ++it) {
        if (it->order.side == incoming.side)
          continue;
        const bool crosses = incoming.side == Side::buy
                                 ? it->order.price <= incoming.price
                                 : it->order.price >= incoming.price;
        if (!crosses)
          continue;
        if (best == reference.end() ||
            (incoming.side == Side::buy
                 ? it->order.price < best->order.price
                 : it->order.price > best->order.price) ||
            (it->order.price == best->order.price &&
             it->priority < best->priority))
          best = it;
      }
      if (best == reference.end())
        break;
      const auto quantity = std::min(incoming.quantity, best->order.quantity);
      expected.push_back({VenueReportKind::fill, id, best->order.id, quantity,
                          best->order.price});
      incoming.quantity -= quantity;
      best->order.quantity -= quantity;
      if (!best->order.quantity)
        reference.erase(best);
    }
    if (incoming.quantity)
      reference.push_back({incoming, ++priority});
    assert(randomized.submit(original));
    const auto actual = drain(randomized);
    assert(actual.size() == 1 + 2 * expected.size());
    for (unsigned i = 0; i < expected.size(); ++i) {
      const auto &a = actual[1 + 2 * i];
      const auto &b = expected[i];
      assert(a.contra == b.contra && a.price == b.price &&
             a.quantity == b.quantity);
    }
    assert(randomized.active() == reference.size());
    for (const auto &order : reference) {
      const auto *actual_order = randomized.find(order.order.id);
      assert(actual_order && actual_order->quantity == order.order.quantity);
    }
  }
}
