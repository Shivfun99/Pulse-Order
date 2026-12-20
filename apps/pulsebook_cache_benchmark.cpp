#include "pulsebook/bench/statistics.hpp"
#include "pulsebook/strategy/imbalance_strategy.hpp"
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sys/resource.h>
#include <x86intrin.h>

int main(int argc, char **argv) {
  if (argc != 3 || std::string_view(argv[1]) != "--output")
    return 1;
  using Clock = std::chrono::steady_clock;
  std::filesystem::create_directories(argv[2]);
  pulsebook::BookSnapshot snapshot{};
  for (unsigned i = 0; i < 5; ++i) {
    snapshot.bids[i] = {100 - static_cast<pulsebook::PriceTicks>(i), 1000,
                        true};
    snapshot.asks[i] = {101 + static_cast<pulsebook::PriceTicks>(i), 10, true};
  }
  alignas(64) pulsebook::FixedL2Book book;
  if (!book.replace(snapshot))
    return 1;
  pulsebook::ImbalanceStrategy strategy;
  pulsebook::bench::Statistics warm, cold, timer;
  for (unsigned i = 0; i < 10000; ++i) {
    const auto a = Clock::now();
    const auto b = Clock::now();
    timer.record(
        std::chrono::duration_cast<std::chrono::nanoseconds>(b - a).count());
  }
  const auto wall_start = Clock::now();
  for (unsigned i = 0; i < 21000; ++i) {
    asm volatile("" : "+m"(book) : : "memory");
    const auto warm_start = Clock::now();
    const auto warm_result = strategy.evaluate(book);
    asm volatile("" : : "m"(warm_result) : "memory");
    const auto warm_end = Clock::now();
    for (std::size_t offset = 0; offset < sizeof(book); offset += 64)
      _mm_clflush(reinterpret_cast<const char *>(&book) + offset);
    _mm_mfence();
    asm volatile("" : "+m"(book) : : "memory");
    const auto cold_start = Clock::now();
    const auto cold_result = strategy.evaluate(book);
    asm volatile("" : : "m"(cold_result) : "memory");
    const auto cold_end = Clock::now();
    if (warm_result.signal != pulsebook::Signal::buy ||
        cold_result.signal != pulsebook::Signal::buy)
      return 1;
    if (i >= 1000) {
      warm.record(std::chrono::duration_cast<std::chrono::nanoseconds>(
                      warm_end - warm_start)
                      .count());
      cold.record(std::chrono::duration_cast<std::chrono::nanoseconds>(
                      cold_end - cold_start)
                      .count());
    }
  }
  const std::string output = argv[2];
  std::ofstream csv(output + "/latency.csv");
  pulsebook::bench::Statistics::header(csv);
  timer.csv(csv, "cache_timer_overhead");
  timer.raw(output + "/cache_timer_overhead.u64");
  warm.csv(csv, "strategy_warm_visible_book");
  cold.csv(csv, "strategy_clflush_visible_book");
  warm.raw(output + "/strategy_warm_visible_book.u64");
  cold.raw(output + "/strategy_clflush_visible_book.u64");
  std::ofstream counts(output + "/counts.json");
  rusage usage{};
  getrusage(RUSAGE_SELF, &usage);
  counts << "{\"iterations\":20000,\"correctness_failures\":0,\"peak_rss_kib\":"
         << usage.ru_maxrss << ",\"wall_seconds\":"
         << std::chrono::duration<double>(Clock::now() - wall_start).count()
         << ",\"eviction\":"
            "\"CLFLUSH all cache lines of the aligned visible book, then "
            "MFENCE; outside timed interval\"}\n";
  std::cout << "Warm and explicitly flushed visible-book strategy cases: 20000 "
               "each, no correctness failures\n";
}
