#include "pulsebook/production/binary_journal.hpp"
#include <cassert>
#include <fstream>
#include <future>
#include <sys/wait.h>

using namespace pulsebook::production;
template <class F> void rejects(F fn) {
  bool rejected{};
  try {
    fn();
  } catch (const std::exception &) {
    rejected = true;
  }
  assert(rejected);
}
int main() {
  char name[] = "/tmp/pulse-journal-XXXXXX";
  const auto directory = std::filesystem::path(mkdtemp(name));
  assert(!directory.empty());
  struct Cleanup {
    std::filesystem::path p;
    ~Cleanup() { std::filesystem::remove_all(p); }
  } cleanup{directory};
  JournalEvent event{7};
  event.size = 8;
  put(event.payload, 0, 1234, 8);
  const auto valid = encode_record(1, event);
  assert(get(decode_record(valid, 1).payload, 0, 8) == 1234);
  // Every bit in the complete record is checked, including reserved bytes.
  for (std::size_t pos = 0; pos < valid.size(); ++pos) {
    auto damaged = valid;
    damaged[pos] ^= std::byte{1};
    rejects([&] { (void)decode_record(damaged, 1); });
  }
  for (const auto profile :
       {Durability::strict, Durability::group, Durability::asynchronous}) {
    const auto path = directory / std::to_string(static_cast<int>(profile));
    JournalOptions options;
    options.profile = profile;
    options.max_records = 3000;
    {
      BinaryJournal journal(path, options);
      rejects([&] { BinaryJournal competing(path, options); });
      auto wrong_thread = std::async(std::launch::async, [&] {
        rejects([&] { (void)journal.try_append(event); });
      });
      wrong_thread.get();
      for (unsigned i = 1; i <= 2000; ++i) {
        std::uint64_t seq{};
        while (!(seq = journal.try_append(event)))
          std::this_thread::yield();
        assert(seq == i);
        if (profile == Durability::strict || i % 128 == 0)
          journal.wait_durable(seq);
      }
      journal.wait_durable(2000);
      assert(journal.metrics().durable == 2000);
      journal.close();
      journal.close();
    }
    unsigned seen{};
    {
      BinaryJournal restored(path, options, [&](auto seq, const auto &e) {
        assert(seq == ++seen);
        assert(e.kind == 7);
      });
    }
    assert(seen == 2000);
  }
  // An explicit durability request must wake async persistence immediately;
  // the periodic interval is a background policy, not a mandatory ACK delay.
  {
    JournalOptions options;
    options.profile = Durability::asynchronous;
    options.async_interval = std::chrono::milliseconds(1000);
    BinaryJournal journal(directory / "async_explicit_barrier", options);
    const auto began = monotonic_ns();
    auto ticket = journal.try_append(event);
    journal.wait_durable(ticket);
    assert(journal.metrics().durable == ticket);
    // /tmp tmpfs, deliberately broad margin; old code waits a full second.
    assert(monotonic_ns() - began < 750'000'000);
  }
  // Native strict transactions synchronize at the requested prefix instead
  // of racing the producer and syncing each intermediate input record.
  {
    JournalOptions options;
    options.coalesce_ready = true;
    BinaryJournal journal(directory / "strict_transaction", options);
    for (unsigned i = 1; i <= 12; ++i)
      assert(journal.try_append(event) == i);
    journal.wait_durable(12);
    auto metrics = journal.metrics();
    assert(metrics.synchronizations == 1 && metrics.written == 12 &&
           metrics.durable == 12 && metrics.blocking_waits == 1);
    // Close still flushes work without an explicit barrier.
    assert(journal.try_append(event) == 13);
    journal.close();
    assert(journal.metrics().durable == 13);
  }
  for (const auto batch : {1U, 4U, 16U, 64U}) {
    for (const auto delay : {0U, 25U, 100U, 500U}) {
      JournalOptions options;
      options.profile = Durability::group;
      options.batch_size = batch;
      options.group_window = std::chrono::microseconds(delay);
      BinaryJournal journal(directory / ("group_" + std::to_string(batch) +
                                         "_" + std::to_string(delay)), options);
      for (unsigned i = 1; i <= 67; ++i)
        assert(journal.try_append(event) == i);
      journal.wait_durable(67);
      assert(journal.metrics().durable == 67);
    }
  }
  // KEEP_SIZE reservation cannot create apparent records at EOF. Replay sees
  // exactly the committed records, including after growing an extent.
  {
    const auto path = directory / "preallocated";
    JournalOptions options;
    options.preallocate = options.coalesce_ready = true;
    options.max_records = 50000;
    {
      BinaryJournal journal(path, options);
      assert(std::filesystem::file_size(path) == 0);
      assert(journal.metrics().preallocated_bytes == 4 * 1024 * 1024);
      for (unsigned i = 1; i <= 45000; ++i) {
        std::uint64_t seq{};
        while (!(seq = journal.try_append(event)))
          journal.wait_durable(journal.metrics().accepted);
        if (i % 512 == 0)
          journal.wait_durable(seq);
      }
      journal.wait_durable(45000);
      assert(std::filesystem::file_size(path) == 45000 * 96);
      assert(journal.metrics().preallocated_bytes == options.max_records * 96);
    }
    unsigned seen{};
    BinaryJournal recovered(path, options, [&](auto sequence, const auto &) {
      assert(sequence == ++seen);
    });
    assert(seen == 45000 && recovered.metrics().durable == 45000);
  }
  // Queue saturation while a writer is stalled rejects explicitly and consumes
  // no event IDs. Closing drains every accepted event before releasing flock.
  std::promise<void> started, release;
  auto ready = release.get_future().share();
  {
    BinaryJournal journal(
        directory / "saturation", {}, {}, [&](const char *stage, auto seq) {
          if (std::string_view(stage) == "before_write" && seq == 1) {
            started.set_value();
            ready.wait();
          }
        });
    assert(journal.try_append(event) == 1);
    started.get_future().wait();
    for (unsigned i = 0; i < 1024; ++i)
      assert(journal.try_append(event) == i + 2);
    assert(journal.try_append(event) == 0);
    assert(journal.metrics().high_water == 1024);
    release.set_value();
    journal.wait_durable(1025);
  }
  // A failed write/sync cannot publish a durable completion or accept work.
  for (const char *boundary :
       {"before_write", "after_write", "before_sync", "after_sync"}) {
    const auto path = directory / boundary;
    BinaryJournal journal(path, {}, {}, [&](const char *stage, auto) {
      if (std::string_view(stage) == boundary)
        throw std::runtime_error("injected I/O failure");
    });
    assert(journal.try_append(event) == 1);
    rejects([&] { journal.wait_durable(1); });
    rejects([&] { (void)journal.try_append(event); });
    rejects([&] { journal.close(); });
  }
  {
    JournalOptions options;
    options.max_records = 1;
    BinaryJournal journal(directory / "capacity", options);
    assert(journal.try_append(event) == 1);
    journal.wait_durable(1);
    assert(!journal.try_append(event));
  }
  // Actual process exit at write/commit boundaries. Only acknowledged commits
  // are required to survive; pre-ACK complete records may also survive.
  for (const char *boundary :
       {"before_write", "after_write", "before_sync", "after_sync"}) {
    const auto path = directory / (std::string("crash_") + boundary);
    const auto child = fork();
    assert(child >= 0);
    if (!child) {
      BinaryJournal journal(path, {}, {}, [&](const char *stage, auto) {
        if (std::string_view(stage) == boundary)
          kill(getpid(), SIGKILL);
      });
      (void)journal.try_append(event);
      journal.wait_durable(1);
      _exit(9);
    }
    int status{};
    assert(waitpid(child, &status, 0) == child);
    assert(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL);
    unsigned seen{};
    BinaryJournal recovered(path, {}, [&](auto, const auto &e) {
      ++seen;
      assert(e.kind == 7);
    });
    if (std::string_view(boundary) == "after_sync")
      assert(seen == 1);
  }
  const auto torn = directory / "torn";
  {
    std::ofstream out(torn);
    out << "PULS";
  }
  chmod(torn.c_str(), 0600);
  rejects([&] { BinaryJournal journal(torn); });
  const auto corrupt = directory / "corrupt";
  {
    std::ofstream out(corrupt, std::ios::binary);
    auto bad = valid;
    bad[40] ^= std::byte{1};
    out.write(reinterpret_cast<const char *>(bad.data()), bad.size());
  }
  chmod(corrupt.c_str(), 0600);
  rejects([&] { BinaryJournal journal(corrupt); });
  std::filesystem::create_symlink(directory / "0", directory / "symlink");
  rejects([&] { BinaryJournal journal(directory / "symlink"); });
}
