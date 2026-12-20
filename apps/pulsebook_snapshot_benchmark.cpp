#include "pulsebook/bench/statistics.hpp"
#include "pulsebook/production/journal_snapshot.hpp"
#include <charconv>
#include <fstream>
#include <future>
#include <iostream>
using namespace pulsebook::production;
int main(int argc, char **argv) {
  try {
    if (argc != 5 || std::string_view(argv[1]) != "--output" ||
        std::string_view(argv[3]) != "--count")
      throw std::runtime_error(
          "usage: --output NEW_PRIVATE_DIRECTORY --count 10000");
    const std::string_view text(argv[4]);
    std::uint64_t count{};
    const auto parsed =
        std::from_chars(text.data(), text.data() + text.size(), count);
    if (parsed.ec != std::errc{} || parsed.ptr != text.data() + text.size() ||
        !count || count > 100000)
      throw std::runtime_error("snapshot count bound");
    const std::filesystem::path output(argv[2]);
    if (!std::filesystem::create_directory(output) ||
        chmod(output.c_str(), 0700))
      throw std::runtime_error("new private output required");
    JournalOptions options;
    options.profile = Durability::group;
    options.max_records = 2 * count;
    BinaryJournal journal(output / "events.wal", options);
    JournalEvent event{1};
    event.size = 8;
    pulsebook::bench::Statistics before, concurrent;
    std::uint64_t backpressure{}, last{};
    auto append = [&](std::uint64_t id, pulsebook::bench::Statistics &stats) {
      put(event.payload, 0, id, 8);
      const auto start = monotonic_ns();
      while (!(last = journal.try_append(event))) {
        ++backpressure;
        std::this_thread::yield();
      }
      stats.record(monotonic_ns() - start);
      if (id % 256 == 0)
        journal.wait_durable(last);
    };
    for (std::uint64_t id = 1; id <= count; ++id)
      append(id, before);
    journal.wait_durable(last);
    const auto prefix = journal.metrics().durable;
    auto worker = std::async(std::launch::async, [&] {
      return journal_snapshot(journal, output / "journal.snapshot");
    });
    for (std::uint64_t id = count + 1; id <= 2 * count; ++id)
      append(id, concurrent);
    journal.wait_durable(last);
    const auto snapshot = worker.get();
    journal.close();
    const auto restored =
        restore_journal_snapshot(output / "journal.snapshot",
                                 output / "restored.wal", options.max_records);
    std::uint64_t seen{};
    {
      BinaryJournal reference(
          output / "restored.wal", options, [&](auto seq, const auto &e) {
            if (seq != ++seen || get(e.payload, 0, 8) != seq)
              throw std::runtime_error("snapshot independent payload mismatch");
          });
    }
    if (seen != snapshot.sequence || restored.sequence != seen ||
        snapshot.sequence < prefix)
      throw std::runtime_error("snapshot prefix invariant");
    std::ofstream csv(output / "snapshot_latency.csv");
    pulsebook::bench::Statistics::header(csv);
    before.csv(csv, "journal_admission_without_snapshot");
    concurrent.csv(csv, "journal_admission_concurrent_snapshot");
    std::ofstream json(output / "snapshot_benchmark.json");
    json << "{\"status\":\"PASS\",\"scope\":\"Candidate journal prefix "
            "snapshot, not financial/book coordinated "
            "recovery\",\"records_before\":"
         << count << ",\"records_after\":" << 2 * count
         << ",\"snapshot_sequence\":" << snapshot.sequence
         << ",\"restored_records\":" << seen
         << ",\"snapshot_bytes\":" << snapshot.bytes
         << ",\"capture_including_mutex_wait_ns\":" << snapshot.capture_ns
         << ",\"snapshot_completion_ns\":" << snapshot.completion_ns
         << ",\"restore_ns\":" << restored.completion_ns
         << ",\"backpressure_retries\":" << backpressure
         << ",\"consistent_prefix\":true}\n";
    if (!json || !csv)
      throw std::runtime_error("snapshot report write");
  } catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
  }
}
