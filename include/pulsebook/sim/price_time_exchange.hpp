#pragma once

#include <algorithm>
#include <array>
#include <cstdint>
#include <limits>
#include <stdexcept>

#include "pulsebook/common/types.hpp"

namespace pulsebook::sim {

enum class VenueKind { limit, market };
enum class VenueReportKind { acknowledged, fill, canceled, replaced, rejected };
struct VenueOrder {
  std::uint64_t id{};
  InstrumentId instrument{77};
  Side side{Side::buy};
  VenueKind kind{VenueKind::limit};
  PriceTicks price{};
  Quantity quantity{};
};
struct VenueReport {
  VenueReportKind kind{};
  std::uint64_t id{}, contra{};
  Quantity quantity{};
  PriceTicks price{};
};
struct VenueNoTrace {
  void acknowledged() const noexcept {}
  void first_fill() const noexcept {}
  void matched() const noexcept {}
};

// Independent simulated venue, not a replay-based hypothetical-fill estimator.
// Fixed storage and bounded reports make backpressure explicit before mutation.
// O(Capacity) best-order selection is intentionally straightforward and
// testable.
template <std::size_t Capacity = 256> class PriceTimeExchange {
  struct Resting {
    VenueOrder order;
    std::uint64_t priority{};
    bool active{};
  };

public:
  template <class Trace = VenueNoTrace>
  bool submit(const VenueOrder &request, Trace trace = {}) {
    if (report_count_) {
      return false;
    }
    if (!valid(request) || request.id <= highest_id_) {
      emit({VenueReportKind::rejected, request.id});
      trace.matched();
      return true;
    }
    Resting *free{};
    for (auto &order : orders_) {
      if (!order.active) {
        free = &order;
        break;
      }
    }
    if (!free && request.kind == VenueKind::limit) {
      // A marketable limit can execute without needing another resting slot.
      // If it leaves a remainder, consuming all crossed liquidity frees a slot.
      const bool crosses = std::any_of(orders_.begin(), orders_.end(), [&](const auto &order) {
        return order.active && order.order.instrument == request.instrument &&
            order.order.side != request.side && (request.side == Side::buy
              ? order.order.price <= request.price : order.order.price >= request.price);
      });
      if (!crosses) {
        emit({VenueReportKind::rejected, request.id});
        trace.matched();
        return true;
      }
    }
    highest_id_ = request.id;
    emit({VenueReportKind::acknowledged, request.id});
    trace.acknowledged();
    auto incoming = request;
    bool first = true;
    while (incoming.quantity) {
      Resting *best{};
      for (auto &candidate : orders_) {
        if (!candidate.active ||
            candidate.order.instrument != incoming.instrument ||
            candidate.order.side == incoming.side) {
          continue;
        }
        const bool crosses = incoming.kind == VenueKind::market ||
                             (incoming.side == Side::buy
                                  ? candidate.order.price <= incoming.price
                                  : candidate.order.price >= incoming.price);
        if (!crosses) {
          continue;
        }
        if (!best ||
            (incoming.side == Side::buy
                 ? candidate.order.price < best->order.price
                 : candidate.order.price > best->order.price) ||
            (candidate.order.price == best->order.price &&
             candidate.priority < best->priority)) {
          best = &candidate;
        }
      }
      if (!best) {
        break;
      }
      const auto quantity = std::min(incoming.quantity, best->order.quantity);
      emit({VenueReportKind::fill, incoming.id, best->order.id, quantity,
            best->order.price});
      emit({VenueReportKind::fill, best->order.id, incoming.id, quantity,
            best->order.price});
      if (first) {
        trace.first_fill();
        first = false;
      }
      incoming.quantity -= quantity;
      best->order.quantity -= quantity;
      best->active = best->order.quantity != 0;
    }
    if (incoming.quantity && incoming.kind == VenueKind::limit) {
      if (!free) {
        for (auto &order : orders_) if (!order.active) { free = &order; break; }
      }
      if (!free) throw std::logic_error("Venue storage invariant after matching");
      *free = {incoming, ++priority_, true};
    } else if (incoming.quantity) {
      // Market remainder is canceled, never left resting at a fictitious price.
      emit({VenueReportKind::canceled, incoming.id, 0, incoming.quantity});
    }
    trace.matched();
    return true;
  }
  bool cancel(const std::uint64_t id) {
    if (report_count_)
      return false;
    for (auto &value : orders_)
      if (value.active && value.order.id == id) {
        emit({VenueReportKind::canceled, id, 0, value.order.quantity});
        value.active = false;
        return true;
      }
    emit({VenueReportKind::rejected, id});
    return true;
  }
  template <class Trace = VenueNoTrace>
  bool replace(const std::uint64_t old_id, const VenueOrder &replacement,
               Trace trace = {}) {
    if (report_count_)
      return false;
    for (auto &value : orders_)
      if (value.active && value.order.id == old_id) {
        if (!valid(replacement) || replacement.id <= highest_id_ ||
            replacement.instrument != value.order.instrument ||
            replacement.side != value.order.side ||
            replacement.kind != VenueKind::limit) {
          emit({VenueReportKind::rejected, replacement.id});
          return true;
        }
        value.active = false;
        // Replacement loses time priority even at the same price.
        const bool result = submit(replacement, trace);
        reports_[0].kind = VenueReportKind::replaced;
        reports_[0].contra = old_id;
        return result;
      }
    emit({VenueReportKind::rejected, replacement.id});
    return true;
  }
  bool pop(VenueReport &report) noexcept {
    if (!report_count_)
      return false;
    report = reports_[report_head_++];
    --report_count_;
    if (!report_count_)
      report_head_ = report_tail_ = 0;
    return true;
  }
  std::size_t active() const noexcept {
    std::size_t count{};
    for (const auto &value : orders_)
      count += value.active;
    return count;
  }
  const VenueOrder *find(const std::uint64_t id) const noexcept {
    for (const auto &value : orders_)
      if (value.active && value.order.id == id)
        return &value.order;
    return nullptr;
  }

private:
  static bool valid(const VenueOrder &request) {
    return request.id && request.instrument && is_valid_side(request.side) &&
           request.quantity &&
           (request.kind == VenueKind::limit
                ? request.price > 0
                : request.kind == VenueKind::market && request.price == 0);
  }
  void emit(const VenueReport report) noexcept {
    reports_[report_tail_++] = report;
    ++report_count_;
  }
  std::array<Resting, Capacity> orders_{};
  std::array<VenueReport, 2 * Capacity + 4> reports_{};
  std::size_t report_head_{}, report_tail_{}, report_count_{};
  std::uint64_t highest_id_{}, priority_{};
};
} // namespace pulsebook::sim
