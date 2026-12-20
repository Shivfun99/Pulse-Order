#include "pulsebook/bench/statistics.hpp"
#include "pulsebook/production/binary_journal.hpp"
#include <charconv>
#include <fstream>
#include <iostream>
#include <sys/resource.h>
#include <vector>
using namespace pulsebook::production;
int main(int argc, char **argv) {
  try {
    if (argc != 5 || std::string_view(argv[1]) != "--output" ||
        std::string_view(argv[3]) != "--count")
      throw std::runtime_error("usage: pulsebook_journal_benchmark --output "
                               "NEW_DIRECTORY --count 10000");
    std::uint64_t count{};
    const std::string_view input(argv[4]);
    auto parsed =
        std::from_chars(input.data(), input.data() + input.size(), count);
    if (parsed.ec != std::errc{} || parsed.ptr != input.data() + input.size() ||
        !count || count > 1000000)
      throw std::runtime_error("count bound");
    const std::filesystem::path output(argv[2]);
    if (!std::filesystem::create_directory(output))
      throw std::runtime_error("output must be new");
    if (chmod(output.c_str(), 0700))
      throw std::runtime_error("output permissions");
    std::ofstream csv(output / "journal_latency.csv");
    pulsebook::bench::Statistics::header(csv);
    std::ofstream json(output / "journal_benchmark.json");
    json << "{\"scope\":\"96-byte journal records only; not integrated "
            "trading\",\"trials\":[";
    bool first = true;
    for (auto profile :
         {Durability::strict, Durability::group, Durability::asynchronous}) {
      const std::string name = profile == Durability::strict  ? "strict"
                               : profile == Durability::group ? "group"
                                                              : "asynchronous";
      for (const std::size_t window : {1U, 64U}) {
        JournalOptions options;
        options.profile = profile;
        options.max_records = count;
        options.group_window = std::chrono::microseconds(100);
        const auto file =
            output / (name + "_" + std::to_string(window) + ".wal");
        BinaryJournal journal(file, options);
        JournalEvent event{1};
        event.size = 16;
        pulsebook::bench::Statistics enqueue, commit, ack, overhead;
        for (unsigned i = 0; i < 10000; ++i) {
          auto t = monotonic_ns();
          overhead.record(monotonic_ns() - t);
        }
        std::vector<std::pair<std::uint64_t, std::uint64_t>> pending;
        pending.reserve(window);
        const auto began = monotonic_ns();
        std::uint64_t backpressure{}, largest_loss{};
        for (std::uint64_t i = 0; i < count; ++i) {
          put(event.payload, 0, i, 8);
          put(event.payload, 8, ~i, 8);
          const auto start = monotonic_ns();
          const auto ticket = journal.try_append(event);
          if (!ticket) {
            ++backpressure;
            throw std::runtime_error(
                "unexpected journal benchmark admission rejection");
          }
          const auto enqueued = monotonic_ns();
          enqueue.record(enqueued - start);
          pending.emplace_back(ticket, start);
          // Async acknowledgement is enqueue only; it does NOT wait for sync.
          if (profile == Durability::asynchronous)
            ack.record(enqueued - start);
          if (pending.size() == window || i + 1 == count) {
            auto metrics = journal.metrics();
            largest_loss =
                std::max(largest_loss, metrics.accepted - metrics.durable);
            journal.wait_durable(ticket);
            const auto finished = monotonic_ns();
            for (const auto &[seq, submitted] : pending) {
              (void)seq;
              commit.record(finished - submitted);
              if (profile != Durability::asynchronous)
                ack.record(finished - submitted);
            }
            pending.clear();
          }
        }
        const auto wall = monotonic_ns() - began;
        const auto m = journal.metrics();
        journal.close();
        const auto recover_started = monotonic_ns();
        std::uint64_t seen{};
        {
          BinaryJournal restored(file, options, [&](auto seq, const auto &e) {
            if (seq != ++seen || get(e.payload, 0, 8) != seq - 1 ||
                get(e.payload, 8, 8) != ~(seq - 1))
              throw std::runtime_error("reference replay mismatch");
          });
        }
        const auto recovery = monotonic_ns() - recover_started;
        const auto label = name + "_window_" + std::to_string(window);
        enqueue.csv(csv, label + "_enqueue");
        commit.csv(csv, label + "_observed_durable");
        ack.csv(csv, label + "_ack");
        overhead.csv(csv, label + "_timer");
        struct rusage usage{};
        getrusage(RUSAGE_SELF, &usage);
        if (!first)
          json << ',';
        first = false;
        json
            << "{\"profile\":\"" << name << "\",\"window\":" << window
            << ",\"records\":" << count << ",\"replayed\":" << seen
            << ",\"wall_ns\":" << wall << ",\"records_per_second\":"
            << static_cast<double>(count) * 1e9 / wall
            << ",\"recovery_ns\":" << recovery
            << ",\"backpressure\":" << backpressure
            << ",\"queue_high_water\":" << m.high_water
            << ",\"batches\":" << m.batches
            << ",\"synchronizations\":" << m.synchronizations
            << ",\"write_ns_total\":" << m.write_ns
            << ",\"sync_ns_total\":" << m.sync_ns
            << ",\"max_observed_pending_durability\":" << largest_loss
            << ",\"peak_rss_kib\":" << usage.ru_maxrss
            << ",\"acknowledged_loss_contract\":\""
            << (profile == Durability::asynchronous
                    ? "all acknowledged records since last successful sync may "
                      "be lost; interval is a target, not a worst-case bound"
                    : "zero acknowledged records under OS/filesystem/device "
                      "sync contract; not power-loss certified")
            << "\"}";
      }
    }
    json << "]}\n";
    if (!json || !csv)
      throw std::runtime_error("benchmark report write");
    return 0;
  } catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
  }
}
