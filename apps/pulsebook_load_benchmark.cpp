#include <atomic>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <memory>
#include <pthread.h>
#include <sched.h>
#include <sys/resource.h>
#include <thread>
#include <vector>

#include "pulsebook/bench/options.hpp"
#include "pulsebook/bench/spsc_queue.hpp"
#include "pulsebook/bench/statistics.hpp"
#include "pulsebook/replay/itch_reader.hpp"
#include "pulsebook/replay/trading_pipeline.hpp"

namespace {
using namespace pulsebook;
using namespace pulsebook::replay;
using Clock = std::chrono::steady_clock;
std::uint64_t now() {
  return std::chrono::duration_cast<std::chrono::nanoseconds>(
             Clock::now().time_since_epoch())
      .count();
}
void pin(unsigned cpu) {
  cpu_set_t set;
  CPU_ZERO(&set);
  CPU_SET(cpu, &set);
  if (pthread_setaffinity_np(pthread_self(), sizeof(set), &set))
    throw std::runtime_error("CPU affinity failed");
}
struct Item {
  ItchEvent event;
  std::uint64_t sequence{}, due{}, emitted{};
};
struct Options {
  std::string file, output, symbol{"AAPL"};
  unsigned cpu{}, producer{2}, burst{1};
  std::uint64_t count{100000}, rate{1000000};
  bool drop{}, full{}, pooled{}, stream{};
};
Options parse(int argc, char **argv) {
  Options o;
  for (int i = 1; i < argc; ++i) {
    std::string flag = argv[i];
    if (flag == "--stream") {
      o.stream = true;
      continue;
    }
    if (flag == "--pooled") {
      o.pooled = true;
      continue;
    }
    if (flag == "--drop-on-full") {
      o.drop = true;
      continue;
    }
    if (flag == "--full-market") {
      o.full = true;
      continue;
    }
    if (++i == argc)
      throw std::invalid_argument("Missing option value");
    std::string value = argv[i];
    if (flag == "--dataset")
      o.file = value;
    else if (flag == "--output")
      o.output = value;
    else if (flag == "--symbol")
      o.symbol = value;
    else if (flag == "--cpu")
      o.cpu = bench::number<unsigned>(value);
    else if (flag == "--producer-cpu")
      o.producer = bench::number<unsigned>(value);
    else if (flag == "--rate")
      o.rate = bench::number<std::uint64_t>(value);
    else if (flag == "--count")
      o.count = bench::number<std::uint64_t>(value);
    else if (flag == "--burst")
      o.burst = bench::number<unsigned>(value);
    else
      throw std::invalid_argument("Unknown option");
  }
  if (o.file.empty() || o.output.empty() || !o.rate || o.rate > 1000000000 ||
      !o.count || o.count > (o.stream ? 300000000ULL : 2000000ULL) ||
      !o.burst || o.cpu == o.producer || o.cpu >= CPU_SETSIZE ||
      o.producer >= CPU_SETSIZE)
    throw std::invalid_argument("Invalid load benchmark configuration");
  return o;
}
} // namespace
int main(int argc, char **argv) {
  try {
    const auto o = parse(argc, argv);
    std::filesystem::create_directories(o.output);
    // Bounded selected-event cache, not the multi-gigabyte source file in RAM.
    std::ifstream input(o.file, std::ios::binary);
    if (!input)
      throw std::runtime_error("Cannot open dataset");
    ItchReader reader(input);
    auto pipeline =
        std::make_unique<TradingPipeline>(o.pooled, o.full ? 1000000 : 65536);
    std::vector<ItchEvent> workload;
    workload.reserve(o.stream ? 1 : o.count);
    std::span<const std::byte> raw;
    ItchEvent event;
    std::uint16_t selected{};
    bool open{};
    std::uint64_t warmed{}, open_warmed{};
    while (workload.size() < (o.stream ? 1 : o.count) && reader.next(raw)) {
      if (!decode_itch(raw, event))
        throw std::runtime_error("Unsupported workload record");
      if (event.type == 'R' && stock_name(event.stock) == o.symbol)
        selected = event.locate;
      if (event.type == 'S' && event.state == 'Q')
        open = true;
      if (!(o.full || (selected && event.locate == selected) ||
            event.type == 'S'))
        continue;
      if (!open || open_warmed < 10000) {
        auto result = pipeline->process(event);
        pipeline->synthetic_fill(result);
        warmed += event.book_event();
        if (open)
          open_warmed += event.book_event();
      } else
        workload.push_back(event);
    }
    if (workload.size() != (o.stream ? 1 : o.count))
      throw std::runtime_error("Insufficient historical events after "
                               "market-open warmup; reduce --count");
    pipeline->book.verify_invariants();
    auto queue = std::make_unique<bench::SpscQueue<Item, 8192>>();
    std::atomic<bool> done{}, failed{};
    std::atomic<std::uint64_t> start{};
    std::uint64_t drops{}, offered{}, processed{}, invalidated{}, gaps{},
        orders{}, rejections{}, peak{}, backlog{}, producer_waits{};
    bench::Statistics processing, queue_wait, end_to_end, producer_late, timer;
    for (unsigned i = 0; i < 10000; ++i) {
      const auto a = now();
      const auto b = now();
      timer.record(b - a);
    }
    std::string error, producer_error;
    bool source_eof{};
    const auto wall_start = now();
    std::thread producer([&] {
      try {
        pin(o.producer);
        while (!start.load(std::memory_order_acquire)) {
          if (failed.load()) {
            done.store(true, std::memory_order_release);
            return;
          }
          std::this_thread::yield();
        }
        const auto epoch = start.load();
        for (std::uint64_t i = 0; i < o.count && !failed.load(); ++i) {
          ItchEvent next_event;
          if (!o.stream || !i) {
            next_event = workload[o.stream ? 0 : i];
          } else {
            bool found{};
            while (reader.next(raw)) {
              if (!decode_itch(raw, next_event))
                throw std::runtime_error("Unsupported streamed record");
              if (o.full || (selected && next_event.locate == selected) ||
                  next_event.type == 'S') {
                found = true;
                break;
              }
            }
            if (!found) {
              source_eof = true;
              break;
            }
          }
          const auto due =
              epoch + (i / o.burst) * o.burst * 1000000000ULL / o.rate;
          for (;;) {
            const auto current = now();
            if (current >= due)
              break;
            if (due - current > 100000)
              std::this_thread::sleep_for(std::chrono::microseconds(20));
          }
          Item item{next_event, i, due, now()};
          ++offered;
          if (o.drop) {
            if (!queue->push(item)) {
              producer_late.record(item.emitted - due);
              ++drops;
              continue;
            }
          } else {
            while (!queue->push(item)) {
              ++producer_waits;
              if (failed.load())
                break;
              std::this_thread::yield();
              item.emitted = now();
            }
          }
          producer_late.record(item.emitted - due);
          peak = std::max(peak, queue->occupancy());
          const auto arrived = std::min<std::uint64_t>(
              o.count, (now() - epoch) * o.rate / 1000000000ULL);
          if (arrived > offered)
            backlog = std::max(backlog, arrived - offered);
        }
      } catch (const std::exception &e) {
        producer_error = e.what();
        failed.store(true);
      }
      done.store(true, std::memory_order_release);
    });
    try {
      pin(o.cpu);
      start.store(now() + 10000000, std::memory_order_release);
      std::uint64_t expected{};
      bool synchronized = true;
      Item item;
      for (;;) {
        if (!queue->pop(item)) {
          if (done.load(std::memory_order_acquire)) {
            if (!queue->pop(item))
              break;
          } else {
            std::this_thread::yield();
            continue;
          }
        }
        const auto begin = now();
        if (item.sequence != expected) {
          ++gaps;
          synchronized = false;
        }
        expected = item.sequence + 1;
        if (!synchronized) {
          queue_wait.record(begin - item.emitted);
          ++invalidated;
          continue;
        }
        auto result = pipeline->process(item.event);
        const auto end = now();
        queue_wait.record(begin - item.emitted);
        processing.record(end - begin);
        end_to_end.record(end - item.due);
        ++processed;
        orders += result.order;
        rejections += result.rejected;
        pipeline->synthetic_fill(result);
      }
    } catch (const std::exception &e) {
      error = e.what();
      failed.store(true);
    }
    producer.join();
    if (!producer_error.empty())
      error = producer_error;
    const auto finish = now();
    if (!failed.load() && !o.drop)
      pipeline->book.verify_invariants();
    const double wall = (finish - wall_start) / 1e9;
    const double service =
        finish > start.load() ? (finish - start.load()) / 1e9 : 0;
    rusage usage{};
    getrusage(RUSAGE_SELF, &usage);
    std::ofstream csv(o.output + "/latency.csv");
    bench::Statistics::header(csv);
    timer.csv(csv, "load_timer_overhead");
    timer.raw(o.output + "/load_timer_overhead.u64");
    processing.csv(csv, "load_processing");
    queue_wait.csv(csv, "load_queue_wait");
    end_to_end.csv(csv, "load_intended_arrival_to_order_ready");
    producer_late.csv(csv, "producer_lateness");
    processing.raw(o.output + "/load_processing.u64");
    queue_wait.raw(o.output + "/load_queue_wait.u64");
    end_to_end.raw(o.output + "/load_intended_arrival_to_order_ready.u64");
    producer_late.raw(o.output + "/producer_lateness.u64");
    std::ofstream report(o.output + "/counts.json");
    report << "{\"offered_rate\":" << o.rate
           << ",\"requested_events\":" << o.count
           << ",\"streaming_source\":" << (o.stream ? "true" : "false")
           << ",\"source_eof\":" << (source_eof ? "true" : "false")
           << ",\"pooled\":" << (o.pooled ? "true" : "false")
           << ",\"offered\":" << offered << ",\"processed\":" << processed
           << ",\"drops\":" << drops
           << ",\"invalidated_after_gap\":" << invalidated
           << ",\"gap_events\":" << gaps << ",\"orders\":" << orders
           << ",\"risk_rejections\":" << rejections
           << ",\"peak_queue_occupancy\":" << peak
           << ",\"producer_backlog_peak\":" << backlog
           << ",\"producer_wait_iterations\":" << producer_waits
           << ",\"burst\":" << o.burst
           << ",\"drop_policy\":" << (o.drop ? "true" : "false")
           << ",\"source_records_scanned\":" << reader.records()
           << ",\"warmup_book_events\":" << warmed
           << ",\"wall_seconds\":" << wall << ",\"service_seconds\":" << service
           << ",\"achieved_messages_per_second\":"
           << (service > 0 ? processed / service : 0)
           << ",\"peak_rss_kib\":" << usage.ru_maxrss
           << ",\"failed\":" << (failed.load() ? "true" : "false") << "}\n";
    std::cout << "Load " << o.rate << "/s, processed " << processed
              << ", drops " << drops << ", achieved " << processed / service
              << "/s, error " << error << '\n';
    return failed.load() ? 1 : 0;
  } catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
  }
}
