#include "pulsebook/production/journal_snapshot.hpp"
#include <cassert>
#include <fstream>
#include <future>
using namespace pulsebook::production;
template <class F> void rejects(F fn) {
  bool failed{};
  try {
    fn();
  } catch (const std::exception &) {
    failed = true;
  }
  assert(failed);
}
int main() {
  char directory[] = "/tmp/pulse-snapshot-XXXXXX";
  const std::filesystem::path root(mkdtemp(directory));
  assert(!root.empty());
  struct Cleanup {
    std::filesystem::path p;
    ~Cleanup() { std::filesystem::remove_all(p); }
  } cleanup{root};
  JournalOptions options;
  options.profile = Durability::group;
  options.max_records = 1000;
  JournalEvent event{1};
  event.size = 8;
  SnapshotMetrics metrics;
  {
    BinaryJournal journal(root / "source.wal", options);
    for (unsigned i = 1; i <= 100; ++i) {
      put(event.payload, 0, i, 8);
      assert(journal.try_append(event) == i);
    }
    journal.wait_durable(100);
    auto worker = std::async(std::launch::async, [&] {
      return journal_snapshot(journal, root / "saved.snapshot");
    });
    for (unsigned i = 101; i <= 1000; ++i) {
      put(event.payload, 0, i, 8);
      assert(journal.try_append(event) == i);
    }
    journal.wait_durable(1000);
    metrics = worker.get();
    assert(metrics.sequence >= 100 && metrics.sequence <= 1000);
    assert(metrics.bytes == 32 + metrics.sequence * 96);
    rejects([&] { (void)journal_snapshot(journal, root / "saved.snapshot"); });
  }
  const auto restored = restore_journal_snapshot(root / "saved.snapshot",
                                                 root / "restored.wal", 1000);
  assert(restored.sequence == metrics.sequence);
  unsigned seen{};
  {
    BinaryJournal journal(
        root / "restored.wal", options, [&](auto seq, const auto &e) {
          assert(seq == ++seen && get(e.payload, 0, 8) == seq);
        });
  }
  assert(seen == metrics.sequence);
  rejects([&] {
    (void)restore_journal_snapshot(root / "saved.snapshot",
                                   root / "restored.wal");
  });
  rejects([&] {
    (void)restore_journal_snapshot(root / "saved.snapshot",
                                   root / "too_small.wal", 1);
  });
  std::array<std::byte, 32> header{};
  {
    std::ifstream in(root / "saved.snapshot", std::ios::binary);
    in.read(reinterpret_cast<char *>(header.data()), header.size());
  }
  assert(snapshot_sequence(header, metrics.bytes) == metrics.sequence);
  for (unsigned i = 0; i < 32; ++i) {
    auto bad = header;
    bad[i] ^= std::byte{1};
    rejects([&] { (void)snapshot_sequence(bad, metrics.bytes); });
  }
  std::filesystem::copy_file(root / "saved.snapshot", root / "truncated");
  std::filesystem::resize_file(root / "truncated", metrics.bytes - 1);
  rejects([&] {
    (void)restore_journal_snapshot(root / "truncated", root / "bad.wal");
  });
  assert(!std::filesystem::exists(root / "bad.wal"));
  std::filesystem::copy_file(root / "saved.snapshot", root / "corrupt");
  {
    std::fstream out(root / "corrupt",
                     std::ios::in | std::ios::out | std::ios::binary);
    out.seekp(72);
    out.put('!');
  }
  rejects([&] {
    (void)restore_journal_snapshot(root / "corrupt", root / "bad2.wal");
  });
  assert(!std::filesystem::exists(root / "bad2.wal"));
}
