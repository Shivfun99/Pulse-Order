#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <sys/resource.h>

#include "pulsebook/bench/options.hpp"
#include "pulsebook/bench/statistics.hpp"
#include "pulsebook/order/order_manager.hpp"
#include "pulsebook/production/financial_account.hpp"
#include "pulsebook/sim/price_time_exchange.hpp"
#include "pulsebook/strategy/imbalance_strategy.hpp"
#include "pulsebook/wire/order_packet.hpp"

namespace {
using namespace pulsebook;
using namespace pulsebook::sim;
using Clock = std::chrono::steady_clock;
std::uint64_t ns(Clock::time_point a, Clock::time_point b) {
  return std::chrono::duration_cast<std::chrono::nanoseconds>(b - a).count();
}
struct Trace {
  Clock::time_point *ack, *fill, *match;
  void acknowledged() const {
    asm volatile("" ::: "memory");
    *ack = Clock::now();
  }
  void first_fill() const {
    asm volatile("" ::: "memory");
    *fill = Clock::now();
  }
  void matched() const {
    asm volatile("" ::: "memory");
    *match = Clock::now();
  }
};
template <std::size_t N> void drain(PriceTimeExchange<N> &venue) {
  VenueReport report;
  while (venue.pop(report)) {
  }
}
} // namespace
int main(int argc, char **argv) {
  try {
    std::string output;
    std::uint64_t iterations = 100000;
    for (int i = 1; i < argc; ++i) {
      const std::string flag = argv[i];
      if (++i == argc)
        throw std::invalid_argument("Missing value");
      if (flag == "--output")
        output = argv[i];
      else if (flag == "--iterations")
        iterations = bench::number<std::uint64_t>(argv[i]);
      else
        throw std::invalid_argument("Unknown option");
    }
    if (output.empty() || !iterations || iterations > 10000000)
      throw std::invalid_argument(
          "Required --output DIR; --iterations 1..10000000");
    std::filesystem::create_directories(output);
    const std::array<const char *, 10> risk_names = {"risk_valid",
                                                     "risk_max_quantity",
                                                     "risk_max_order_value",
                                                     "risk_position",
                                                     "risk_pending_exposure",
                                                     "risk_invalid_price",
                                                     "risk_duplicate_id",
                                                     "risk_gross_notional",
                                                     "risk_invalid_side",
                                                     "risk_outstanding_limit"};
    std::array<bench::Statistics, 10> risk;
    bench::Statistics strategy_only, encoding_only, timer;
    const std::array<const char *,8> oms_names={
      "native_oms_submit", "native_oms_ack", "native_oms_partial_fill",
      "native_oms_cancel_request", "native_oms_full_fill", "native_oms_cancel_reject_after_fill",
      "native_reservation_release", "candidate_financial_partial_close"};
    std::array<bench::Statistics,8> oms_stats;
    for (unsigned i = 0; i < 10000; ++i) {
      const auto a = Clock::now();
      const auto b = Clock::now();
      timer.record(ns(a, b));
    }
    std::array<bench::Statistics, 12> venue_stats;
    const std::array<const char *, 12> venue_names = {
        "sim_match_completion",
        "sim_ack_generation",
        "sim_first_fill_generation",
        "sim_client_ack_receipt",
        "sim_client_first_fill_receipt",
        "sim_cancel",
        "sim_replace",
        "sim_match_uninstrumented",
        "sim_resting_limit",
        "sim_marketable_limit",
        "sim_market_partial_remainder_cancel",
        "sim_duplicate_rejection"};
    std::uint64_t failures{};
    const auto wall_start = Clock::now();
    for (std::uint64_t i = 0; i < iterations + 1000; ++i) {
      OrderManager<64> lifecycle;
      const OrderRequest request{1,100,10,77,1,Side::buy,OrderKind::limit,0};
      auto timed=[&](unsigned stage,auto operation){
        asm volatile("" : "+m"(lifecycle) : : "memory");
        const auto start=Clock::now();
        const bool ok=operation();
        asm volatile("" : : "m"(lifecycle),"r"(ok) : "memory");
        const auto end=Clock::now();failures+=!ok;
        if(i>=1000)oms_stats[stage].record(ns(start,end));
      };
      timed(0,[&]{return lifecycle.submit(request)==SubmitStatus::submitted;});
      timed(1,[&]{return lifecycle.on_report({1,1,ReportType::accepted})==ReportStatus::applied;});
      timed(2,[&]{return lifecycle.on_report({1,2,ReportType::fill,4,100})==ReportStatus::applied;});
      timed(3,[&]{return lifecycle.request_cancel(1);});
      timed(4,[&]{return lifecycle.on_report({1,3,ReportType::fill,6,100})==ReportStatus::applied;});
      timed(5,[&]{return lifecycle.on_report({1,4,ReportType::cancel_rejected})==ReportStatus::applied;});
      RiskGuard reservation;
      if(!reservation.reserve(request))throw std::runtime_error("Reservation seed");
      asm volatile("" : "+m"(reservation) : : "memory");
      const auto release_start=Clock::now();
      const auto released=reservation.release(request,10);
      asm volatile("" : : "m"(reservation),"r"(released) : "memory");
      const auto release_end=Clock::now();failures+=!released;
      production::FinancialAccount account;account.fill(true,1,99);account.fill(true,2,100);
      asm volatile("" : "+m"(account) : : "memory");
      const auto accounting_start=Clock::now();account.fill(false,1,101);
      asm volatile("" : : "m"(account) : "memory");
      const auto accounting_end=Clock::now();
      failures+=account.position!=2||account.cost!=200||account.realized!=2;
      if(i>=1000){oms_stats[6].record(ns(release_start,release_end));oms_stats[7].record(ns(accounting_start,accounting_end));}
      for (unsigned scenario = 0; scenario < risk.size(); ++scenario) {
        RiskLimits limits{100, 1000, 1000000, 64};
        OrderRequest order{2, 100, 10, 77, 1, Side::buy, OrderKind::limit, 0};
        if (scenario == 1)
          order.quantity = 101;
        if (scenario == 2)
          limits.max_order_notional_ticks = 999;
        if (scenario == 3)
          limits.max_absolute_position = 9;
        if (scenario == 4)
          limits.max_absolute_position = 15;
        if (scenario == 5)
          order.price_ticks = 0;
        if (scenario == 7)
          limits.max_notional_ticks = 999;
        if (scenario == 8)
          order.side = static_cast<Side>(99);
        if (scenario == 9)
          limits.max_outstanding_orders = 0;
        RiskGuard guard(limits);
        OrderManager<64> manager(limits);
        if (scenario == 4) {
          auto prior = order;
          prior.client_order_id = 1;
          if (!guard.reserve(prior))
            throw std::runtime_error("Risk seed failed");
        }
        if (scenario == 6) {
          order.client_order_id = 1;
          if (manager.submit(order) != SubmitStatus::submitted)
            throw std::runtime_error("ID seed failed");
        }
        asm volatile("" : "+m"(guard), "+m"(manager), "+m"(order) : : "memory");
        const auto start = Clock::now();
        const bool accepted =
            scenario == 6 ? manager.submit(order) == SubmitStatus::submitted
                          : guard.reserve(order);
        asm volatile("" : : "r"(accepted), "m"(guard), "m"(manager) : "memory");
        const auto end = Clock::now();
        failures += accepted != (scenario == 0);
        if (i >= 1000)
          risk[scenario].record(ns(start, end));
      }
      FixedL2Book visible;
      BookSnapshot snapshot{};
      for (unsigned level = 0; level < 5; ++level) {
        snapshot.bids[level] = {100 - static_cast<PriceTicks>(level),
                                static_cast<Quantity>(i % 3 ? 1000 : 10), true};
        snapshot.asks[level] = {101 + static_cast<PriceTicks>(level), 10, true};
      }
      if (!visible.replace(snapshot))
        throw std::runtime_error("Strategy seed failed");
      ImbalanceStrategy strategy;
      asm volatile("" : "+m"(visible) : : "memory");
      const auto strategy_start = Clock::now();
      const auto decision = strategy.evaluate(visible);
      asm volatile("" : : "m"(decision) : "memory");
      const auto strategy_end = Clock::now();
      failures += (decision.signal == Signal::buy) != (i % 3 != 0);
      wire::OutboundOrderMessage outbound{};
      outbound.client_order_id = i + 1;
      outbound.sequence_number = i + 1;
      outbound.instrument_id = 77;
      outbound.quantity = 10;
      outbound.price_ticks = 101;
      wire::WireMessage encoded{};
      asm volatile("" : "+m"(outbound) : : "memory");
      const auto encode_start = Clock::now();
      const bool encoded_ok = wire::encode_order(outbound, encoded);
      asm volatile("" : : "m"(encoded), "r"(encoded_ok) : "memory");
      const auto encode_end = Clock::now();
      failures += !encoded_ok;
      if (i >= 1000) {
        strategy_only.record(ns(strategy_start, strategy_end));
        encoding_only.record(ns(encode_start, encode_end));
      }
      PriceTimeExchange<64> venue;
      for (unsigned j = 0; j < 4; ++j) {
        if (!venue.submit(
                {j + 1, 77, Side::sell, VenueKind::limit, 101 + j, 4}))
          throw std::runtime_error("Venue seed failed");
        drain(venue);
      }
      Clock::time_point ack{}, fill{}, matched{};
      asm volatile("" : "+m"(venue) : : "memory");
      const auto start = Clock::now();
      if (!venue.submit({5, 77, Side::buy, VenueKind::market, 0, 10},
                        Trace{&ack, &fill, &matched}))
        throw std::runtime_error("Venue backpressure");
      VenueReport report;
      Clock::time_point ack_received{}, fill_received{};
      while (venue.pop(report)) {
        if (report.id == 5 && report.kind == VenueReportKind::acknowledged)
          ack_received = Clock::now();
        if (report.id == 5 && report.kind == VenueReportKind::fill &&
            fill_received == Clock::time_point{})
          fill_received = Clock::now();
      }
      if (i >= 1000) {
        venue_stats[0].record(ns(start, matched));
        venue_stats[1].record(ns(start, ack));
        venue_stats[2].record(ns(start, fill));
        venue_stats[3].record(ns(start, ack_received));
        venue_stats[4].record(ns(start, fill_received));
      }
      asm volatile("" : "+m"(venue) : : "memory");
      const auto cancel_start = Clock::now();
      if (!venue.cancel(3))
        throw std::runtime_error("Cancel backpressure");
      asm volatile("" : : "m"(venue) : "memory");
      const auto cancel_end = Clock::now();
      drain(venue);
      asm volatile("" : "+m"(venue) : : "memory");
      const auto replace_start = Clock::now();
      if (!venue.replace(4, {6, 77, Side::sell, VenueKind::limit, 104, 4}))
        throw std::runtime_error("Replace backpressure");
      asm volatile("" : : "m"(venue) : "memory");
      const auto replace_end = Clock::now();
      drain(venue);
      if (i >= 1000) {
        venue_stats[5].record(ns(cancel_start, cancel_end));
        venue_stats[6].record(ns(replace_start, replace_end));
      }
      asm volatile("" : "+m"(venue) : : "memory");
      const auto plain_start = Clock::now();
      if (!venue.submit({7, 77, Side::buy, VenueKind::market, 0, 4}))
        throw std::runtime_error("Venue backpressure");
      asm volatile("" : : "m"(venue) : "memory");
      const auto plain_end = Clock::now();
      drain(venue);
      if (i >= 1000)
        venue_stats[7].record(ns(plain_start, plain_end));
      const std::array<VenueOrder, 4> cases{{
          {8, 77, Side::buy, VenueKind::limit, 99, 10},
          {9, 77, Side::sell, VenueKind::limit, 99, 4},
          {10, 77, Side::sell, VenueKind::market, 0, 15},
          {10, 77, Side::buy, VenueKind::limit, 99, 1}}};
      for (unsigned scenario = 0; scenario < cases.size(); ++scenario) {
        asm volatile("" : "+m"(venue) : : "memory");
        const auto before = Clock::now();
        if (!venue.submit(cases[scenario]))
          throw std::runtime_error("Venue scenario backpressure");
        asm volatile("" : : "m"(venue) : "memory");
        const auto after = Clock::now();
        if (i >= 1000) venue_stats[8 + scenario].record(ns(before, after));
        unsigned report_count{};
        VenueReport first_report{}, last_report{}, next{};
        while (venue.pop(next)) {
          if (!report_count) first_report = next;
          last_report = next;
          ++report_count;
        }
        if (scenario == 0)
          failures += report_count != 1 || !venue.find(8) || venue.find(8)->quantity != 10;
        if (scenario == 1)
          failures += report_count != 3 || !venue.find(8) || venue.find(8)->quantity != 6;
        if (scenario == 2)
          failures += report_count != 4 || last_report.kind != VenueReportKind::canceled || last_report.quantity != 9 || venue.active() != 0;
        if (scenario == 3)
          failures += report_count != 1 || first_report.kind != VenueReportKind::rejected;
      }
    }
    std::ofstream risk_csv(output + "/component_latency.csv"),
        exchange_csv(output + "/exchange_execution_latency.csv");
    bench::Statistics::header(risk_csv);
    bench::Statistics::header(exchange_csv);
    timer.csv(risk_csv, "component_timer_overhead");
    timer.raw(output + "/component_timer_overhead.u64");
    strategy_only.csv(risk_csv, "strategy_isolated");
    strategy_only.raw(output + "/strategy_isolated.u64");
    encoding_only.csv(risk_csv, "encoding_isolated");
    encoding_only.raw(output + "/encoding_isolated.u64");
    for(unsigned i=0;i<oms_stats.size();++i){
      oms_stats[i].csv(risk_csv,oms_names[i]);
      oms_stats[i].raw(output+"/"+oms_names[i]+".u64");
    }
    for (unsigned i = 0; i < risk.size(); ++i) {
      risk[i].csv(risk_csv, risk_names[i]);
      risk[i].raw(output + "/" + risk_names[i] + ".u64");
    }
    for (unsigned i = 0; i < venue_stats.size(); ++i) {
      venue_stats[i].csv(exchange_csv, venue_names[i]);
      venue_stats[i].raw(output + "/" + venue_names[i] + ".u64");
    }
    rusage usage{};
    getrusage(RUSAGE_SELF, &usage);
    std::ofstream counts(output + "/counts.json");
    counts << "{\"iterations\":" << iterations
           << ",\"correctness_failures\":" << failures
           << ",\"peak_rss_kib\":" << usage.ru_maxrss << ",\"wall_seconds\":"
           << std::chrono::duration<double>(Clock::now() - wall_start).count()
           << "}\n";
    std::cout << "Component iterations " << iterations
              << ", correctness failures " << failures << '\n';
    return failures ? 1 : 0;
  } catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
  }
}
