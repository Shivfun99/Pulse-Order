#include "pulsebook/production/execution_engine.hpp"
#include <cassert>
#include <vector>
using namespace pulsebook::production;
namespace {
template <class F> void rejects(F f) {
  bool caught = false;
  try {
    f();
  } catch (const std::runtime_error &) {
    caught = true;
  }
  assert(caught);
}
std::vector<std::byte> packet(std::uint64_t sequence, unsigned count = 1) {
  std::vector<std::byte> p(20 + count * 14);
  std::memcpy(p.data(), "LOCAL00001", 10);
  put(p, 10, sequence, 8);
  put(p, 18, count, 2);
  for (unsigned i = 0; i < count; ++i) {
    put(p, 20 + i * 14, 12, 2);
    p[22 + i * 14] = std::byte{'S'};
    p[33 + i * 14] = std::byte{'Q'};
  }
  return p;
}
void arbitration() {
  NativeFeed feed;
  std::vector<std::uint64_t> applied;
  auto apply = [&](auto sequence, auto raw) {
    applied.push_back(sequence);
    feed.replay_record(raw);
  };
  assert(feed.receive(0, packet(2), 10, apply) ==
         NativeFeed::State::recovering);
  assert(feed.next() == 1 && applied.empty());
  assert(feed.receive(1, packet(1), 20, apply) == NativeFeed::State::live);
  assert((applied == std::vector<std::uint64_t>{1, 2}));
  feed.receive(0, packet(1, 2), 30, apply);
  assert(applied.size() == 2);
  auto conflict = packet(1);
  conflict.back() = std::byte{'M'};
  rejects([&] { feed.receive(0, conflict, 40, apply); });
  assert(feed.state() == NativeFeed::State::halted);
  rejects([&] { feed.receive(1, packet(3), 50, apply); });
}
void full_window() {
  NativeFeed feed;
  unsigned calls{};
  auto apply = [&](auto, auto raw) {
    ++calls;
    feed.replay_record(raw);
  };
  // Full window, including modulo-colliding sparse sequences, then gap repair.
  for (unsigned i = 2; i <= 1025; ++i)
    feed.receive(i % 2, packet(i), i, apply);
  assert(!calls && feed.next() == 1);
  feed.receive(0, packet(1), 2000, apply);
  assert(calls == 1025 && feed.next() == 1026);
  assert(feed.tick(2'000'000'001) == NativeFeed::State::stale);
  feed.restart();
  assert(feed.next() == 1026);
  auto changed = packet(1025);
  changed.back() = std::byte{'M'};
  rejects([&] { feed.receive(0, changed, 2'000'000'002, apply); });
}
void malformed_atomic() {
  NativeFeed feed;
  unsigned calls{};
  auto apply = [&](auto, auto raw) {
    ++calls;
    feed.replay_record(raw);
  };
  auto p = packet(1, 2);
  p.back() = std::byte{'!'};
  rejects([&] { feed.receive(0, p, 1, apply); });
  assert(!calls && feed.next() == 1);
}
void association_recovery() {
  char path[] = "/tmp/pulse-feed-XXXXXX";
  const auto p = mkdtemp(path);
  assert(p);
  const std::filesystem::path dir = p;
  {
    ExecutionEngine engine(dir);
    const auto message = packet(1);
    engine.receive(0, message, monotonic_ns());
    engine.receive(1, packet(2, 0), monotonic_ns());
    engine.mark(1, 100, monotonic_ns());
    engine.reconcile();
    engine.arm();
    engine.snapshot(dir / "snapshot");
    assert(engine.feed_sequence() == 2);
    engine.close();
  }
  {
    ExecutionEngine engine(dir);
    assert(engine.feed_sequence() == 2 && !engine.armed());
    engine.mark(1, 100, monotonic_ns());
    engine.reconcile();
    rejects([&] { engine.arm(); });
    engine.set_session(true);
    engine.receive(0, packet(2, 0), monotonic_ns());
    engine.receive(1, packet(2, 0), monotonic_ns());
    engine.arm();
    assert(engine.armed());
    engine.close();
  }
  std::filesystem::remove_all(dir);
}
void queued_arrival_stays_stale() {
  char name[] = "/tmp/pulse-queued-feed-XXXXXX";
  const auto p = mkdtemp(name);
  assert(p);
  {
    ExecutionEngine e(p, {}, {}, true);
    const auto now = monotonic_ns();
    e.receive(0, packet(1), now - 2'000'000'000ULL);
    e.receive(1, packet(2, 0), now - 2'000'000'000ULL);
    e.mark(1, 100, now);
    e.reconcile();
    rejects([&] { e.arm(); });
    assert(e.feed_state() == NativeFeed::State::stale);
  }
  std::filesystem::remove_all(p);
}
} // namespace
int main() {
  arbitration();
  full_window();
  malformed_atomic();
  association_recovery();
  queued_arrival_stays_stale();
}
