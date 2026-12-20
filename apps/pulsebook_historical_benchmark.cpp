#include <array>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <sched.h>
#include <span>
#include <string>
#include <sys/resource.h>
#include <thread>

#include "pulsebook/bench/options.hpp"
#include "pulsebook/bench/statistics.hpp"
#include "pulsebook/replay/itch_reader.hpp"
#include "pulsebook/replay/reference_book.hpp"
#include "pulsebook/replay/trading_pipeline.hpp"

namespace {
using Clock = std::chrono::steady_clock;
using namespace pulsebook;
using namespace pulsebook::replay;
std::uint64_t ns(const Clock::time_point a, const Clock::time_point b) {
  return std::chrono::duration_cast<std::chrono::nanoseconds>(b - a).count();
}
struct Options {
  std::string dataset, output, symbol{"AAPL"};
  bool full{}, verify{}, pooled{}, instrument{true};
  std::uint64_t warmup{10000}, limit{};
  unsigned run{};
  double speed{}, rate{};
};
Options parse(int argc, char **argv) {
  Options o;
  for (int i = 1; i < argc; ++i) {
    const std::string flag = argv[i];
    if (flag == "--full-market") {
      o.full = true;
      continue;
    }
    if (flag == "--verify") {
      o.verify = true;
      continue;
    }
    if (flag == "--pooled") {
      o.pooled = true;
      continue;
    }
    if (flag == "--no-instrumentation") {
      o.instrument = false;
      continue;
    }
    if (++i == argc) {
      throw std::invalid_argument("Missing option value");
    }
    const std::string value = argv[i];
    if (flag == "--dataset")
      o.dataset = value;
    else if (flag == "--output")
      o.output = value;
    else if (flag == "--symbol")
      o.symbol = value;
    else if (flag == "--warmup")
      o.warmup = bench::number<std::uint64_t>(value);
    else if (flag == "--max-records")
      o.limit = bench::number<std::uint64_t>(value);
    else if (flag == "--run")
      o.run = bench::number<unsigned>(value);
    else if (flag == "--speed")
      o.speed = bench::number<double>(value);
    else if (flag == "--rate")
      o.rate = bench::number<double>(value);
    else
      throw std::invalid_argument("Unknown option " + flag);
  }
  if (o.dataset.empty() || o.output.empty() || o.speed < 0 || o.rate < 0 ||
      !std::isfinite(o.speed) || !std::isfinite(o.rate) ||
      (o.speed && o.rate)) {
    throw std::invalid_argument(
        "Required --dataset FILE --output DIR; nonnegative --speed/--rate");
  }
  if (o.symbol.empty() || o.symbol.size() > 8 ||
      o.symbol.find_first_not_of("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-") !=
          std::string::npos) {
    throw std::invalid_argument(
        "Use an uppercase symbol of at most eight characters");
  }
  return o;
}
struct Trace {
  std::array<Clock::time_point, 5> *marks{};
  void mark(PipelineStage stage) const {
    (*marks)[static_cast<unsigned>(stage)] = Clock::now();
  }
};
int run(const Options &o) {
  std::filesystem::create_directories(o.output);
  std::ifstream input(o.dataset, std::ios::binary);
  if (!input)
    throw std::runtime_error("Cannot open dataset");
  ItchReader reader(input);
  auto pipeline =
      std::make_unique<TradingPipeline>(o.pooled, o.full ? 1'000'000 : 65536);
  auto reference = o.verify ? std::make_unique<ReferenceBook>() : nullptr;
  constexpr unsigned nstats = 17;
  const std::array<const char *, nstats> names = {"timer_overhead",
                                                  "itch_parse",
                                                  "book_combined",
                                                  "book_add",
                                                  "book_cancel",
                                                  "book_delete",
                                                  "book_replace",
                                                  "book_execute",
                                                  "snapshot",
                                                  "strategy",
                                                  "risk_submit",
                                                  "order_encode",
                                                  "market_data",
                                                  "tick_to_trade_order_ready",
                                                  "tick_to_trade_no_order",
                                                  "best_bid_ask",
                                                  "order_reference_lookup"};
  std::array<bench::Statistics, nstats> stats;
  std::array<std::uint64_t, 256> types{};
  std::array<std::uint64_t, 256> sessions{};
  std::uint64_t valid{}, unsupported{}, malformed{}, skipped{}, events{},
      orders{}, rejected{}, suppressed{}, checks{}, regressions{};
  std::uint64_t first = std::numeric_limits<std::uint64_t>::max(), last{},
                previous{}, pace_first{};
  std::uint16_t selected{};
  unsigned migrations{}, previous_cpu = sched_getcpu();
  bool complete{};
  std::string error;
  std::uint64_t event_digest{1469598103934665603ULL};
  rusage cpu_begin{};
  getrusage(RUSAGE_SELF, &cpu_begin);
  if (o.instrument)
    for (unsigned i = 0; i < 10000; ++i) {
      const auto a = Clock::now();
      const auto b = Clock::now();
      stats[0].record(ns(a, b));
    }
  const auto start = Clock::now();
  try {
    std::span<const std::byte> raw;
    ItchEvent event;
    while (reader.next(raw)) {
      if (o.speed || o.rate) {
        const auto timestamp = itch_timestamp(raw);
        if (!pace_first)
          pace_first = timestamp;
        const double delay_ns =
            o.rate ? (valid + 1) * 1e9 / o.rate
                   : (std::max(pace_first, timestamp) - pace_first) / o.speed;
        const auto headroom = ns(start, Clock::time_point::max());
        if (!std::isfinite(delay_ns) ||
            delay_ns >= static_cast<double>(headroom))
          throw std::runtime_error(
              "Replay delay exceeds monotonic-clock range");
        const auto delay = static_cast<std::int64_t>(delay_ns);
        std::this_thread::sleep_until(start + std::chrono::nanoseconds(delay));
      }
      const auto begin = o.instrument ? Clock::now() : Clock::time_point{};
      if (!decode_itch(raw, event)) {
        ++unsupported;
        throw std::runtime_error("Unsupported ITCH type");
      }
      const auto decoded = o.instrument ? Clock::now() : Clock::time_point{};
      ++valid;
      ++types[static_cast<unsigned char>(event.type)];
      first = std::min(first, event.timestamp);
      last = std::max(last, event.timestamp);
      if (event.timestamp < previous)
        ++regressions;
      previous = event.timestamp;
      if (event.type == 'S')
        sessions[static_cast<unsigned char>(event.state)] = event.timestamp;
      if (event.type == 'R' && stock_name(event.stock) == o.symbol)
        selected = event.locate;
      if (o.full || (selected && event.locate == selected) ||
          event.type == 'S') {
        // Parsing was already timed above; no I/O is inside stage intervals.
        const auto processing_start =
            o.instrument ? Clock::now() : Clock::time_point{};
        std::array<Clock::time_point, 5> marks{};
        PipelineResult result = o.instrument
                                    ? pipeline->process(event, Trace{&marks})
                                    : pipeline->process(event);
        const auto end = o.instrument ? Clock::now() : Clock::time_point{};
        if (event.book_event()) {
          ++events;
          if (o.instrument && events > o.warmup) {
            stats[1].record(ns(begin, decoded));
            const auto book_ns = ns(processing_start, marks[0]);
            stats[2].record(book_ns);
            const unsigned index = (event.type == 'A' || event.type == 'F') ? 3
                                   : event.type == 'X'                      ? 4
                                   : event.type == 'D'                      ? 5
                                   : event.type == 'U'                      ? 6
                                                                            : 7;
            stats[index].record(book_ns);
            stats[8].record(ns(marks[0], marks[1]));
            stats[9].record(ns(marks[1], marks[2]));
            if (marks[3] != Clock::time_point{})
              stats[10].record(ns(marks[2], marks[3]));
            if (result.order)
              stats[11].record(ns(marks[3], marks[4]));
            stats[12].record(ns(begin, marks[0]));
            stats[result.order ? 13 : 14].record(ns(begin, end));
            const auto lookup_start = Clock::now();
            const auto *found = pipeline->book.find(
                event.type == 'U' ? event.replacement : event.reference);
            asm volatile("" : : "r"(found) : "memory");
            const auto lookup_end = Clock::now();
            stats[16].record(ns(lookup_start, lookup_end));
            const auto best_start = Clock::now();
            const auto *state = pipeline->book.symbol(event.locate);
            const auto bid =
                state->bids.empty() ? 0 : state->bids.rbegin()->first;
            const auto ask =
                state->asks.empty() ? 0 : state->asks.begin()->first;
            asm volatile("" : : "r"(bid), "r"(ask) : "memory");
            const auto best_end = Clock::now();
            stats[15].record(ns(best_start, best_end));
          }
          orders += result.order;
          rejected += result.rejected;
          suppressed += result.suppressed;
          event_digest = (event_digest ^ event.reference ^ event.replacement ^
                          event.quantity ^ event.price ^ event.timestamp) *
                         1099511628211ULL;
          pipeline->synthetic_fill(result);
        }
        if (reference) {
          reference->apply(event);
          if (event.book_event() && events % 1'000'000 == 0) {
            reference->compare(pipeline->book);
            ++checks;
          }
        }
      } else
        ++skipped;
      if (valid % 1'000'000 == 0) {
        const unsigned cpu = sched_getcpu();
        migrations += cpu != previous_cpu;
        previous_cpu = cpu;
        rusage usage{};
        getrusage(RUSAGE_SELF, &usage);
        if (usage.ru_maxrss > 4L * 1024 * 1024)
          throw std::runtime_error("4 GiB benchmark memory ceiling reached");
      }
      if (valid % 25'000'000 == 0) {
        std::cerr << "Scanned " << valid << "; selected book events " << events
                  << '\n';
      }
      if (o.limit && valid >= o.limit)
        break;
    }
    complete = !o.limit || valid < o.limit;
    if (!events)
      throw std::runtime_error("No selected book events");
    pipeline->book.verify_invariants();
    if (reference) {
      reference->compare(pipeline->book);
      ++checks;
    }
  } catch (const std::exception &e) {
    error = e.what();
    malformed = unsupported ? 0 : 1;
    complete = false;
  }
  const double wall =
      std::chrono::duration<double>(Clock::now() - start).count();
  rusage usage{};
  getrusage(RUSAGE_SELF, &usage);
  const double cpu =
      usage.ru_utime.tv_sec - cpu_begin.ru_utime.tv_sec +
      (usage.ru_utime.tv_usec - cpu_begin.ru_utime.tv_usec) / 1e6 +
      usage.ru_stime.tv_sec - cpu_begin.ru_stime.tv_sec +
      (usage.ru_stime.tv_usec - cpu_begin.ru_stime.tv_usec) / 1e6;
  std::ofstream csv(o.output + "/latency.csv");
  bench::Statistics::header(csv);
  for (unsigned i = 0; i < nstats; ++i) {
    stats[i].csv(csv, names[i], o.run);
    if (stats[i].count())
      stats[i].raw(o.output + "/" + names[i] + ".u64");
  }
  std::ofstream json(o.output + "/counts.json");
  json << std::setprecision(12)
       << "{\"complete_to_eof\":" << (complete ? "true" : "false")
       << ",\"records_scanned\":" << reader.records()
       << ",\"bytes_consumed\":" << reader.bytes_consumed()
       << ",\"valid_records\":" << valid << ",\"book_events\":" << events
       << ",\"unsupported\":" << unsupported << ",\"malformed\":" << malformed
       << ",\"skipped_records\":" << skipped << ",\"orders\":" << orders
       << ",\"risk_rejections\":" << rejected
       << ",\"session_suppressed\":" << suppressed
       << ",\"instruments\":" << pipeline->book.instruments()
       << ",\"active_orders\":" << pipeline->book.active_orders()
       << ",\"reference_checks\":" << checks
       << ",\"timestamp_regressions\":" << regressions
       << ",\"first_timestamp_ns\":" << first
       << ",\"last_timestamp_ns\":" << last << ",\"wall_seconds\":" << wall
       << ",\"cpu_seconds\":" << cpu
       << ",\"cpu_utilization_percent\":" << (100 * cpu / wall)
       << ",\"peak_rss_kib\":" << usage.ru_maxrss
       << ",\"observed_cpu_migrations\":" << migrations
       << ",\"records_per_second\":" << valid / wall
       << ",\"book_events_per_second\":" << events / wall
       << ",\"instrumented\":" << (o.instrument ? "true" : "false")
       << ",\"pooled\":" << (o.pooled ? "true" : "false")
       << ",\"event_digest\":" << event_digest
       << ",\"order_resource_allocations\":"
       << pipeline->book.allocation().allocations
       << ",\"order_resource_deallocations\":"
       << pipeline->book.allocation().deallocations
       << ",\"order_resource_allocated_bytes\":"
       << pipeline->book.allocation().allocated_bytes
       << ",\"order_resource_peak_bytes\":"
       << pipeline->book.allocation().peak_bytes
       << ",\"error\":" << std::quoted(error) << ",\"types\":{";
  bool comma = false;
  for (unsigned i = 0; i < 256; ++i)
    if (types[i]) {
      if (comma)
        json << ',';
      comma = true;
      json << '"' << static_cast<char>(i) << "\":" << types[i];
    }
  json << "},\"session_markers_ns\":{";
  comma = false;
  for (unsigned i = 0; i < 256; ++i)
    if (sessions[i]) {
      if (comma)
        json << ',';
      comma = true;
      json << '"' << static_cast<char>(i) << "\":" << sessions[i];
    }
  json << "}}\n";
  std::cout << "Records " << valid << ", book events " << events << ", wall "
            << wall << " s, EOF " << complete << ", error " << error << '\n';
  return error.empty() ? 0 : 1;
}
} // namespace
int main(int argc, char **argv) {
  try {
    return run(parse(argc, argv));
  } catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
  }
}
