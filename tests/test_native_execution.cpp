#include "pulsebook/production/execution_engine.hpp"
#include "pulsebook/replay/reference_book.hpp"
#include <cassert>
#include <fstream>
#include <sys/wait.h>
using namespace pulsebook::production;
namespace {
struct Directory {
  std::filesystem::path path;
  Directory() {
    char name[] = "/tmp/pulse-native-XXXXXX";
    const auto p = mkdtemp(name);
    assert(p);
    path = p;
  }
  ~Directory() { std::filesystem::remove_all(path); }
};
template <class F> void rejected(F f) {
  bool caught = false;
  try {
    f();
  } catch (const std::runtime_error &) {
    caught = true;
  }
  assert(caught);
}
ExecutionLimits limits() {
  ExecutionLimits l;
  l.submissions = l.cancels = 100000;
  l.executions = 10000;
  return l;
}
void ready(ExecutionEngine &e) {
  e.mark(1, 100, 1000);
  e.set_session(true);
  e.reconcile();
  e.arm();
}
void lifecycle() {
  Directory d;
  ExecutionEngine e(d.path, limits(), {}, true);
  ready(e);
  auto bytes = e.submit(1, 1, 0, true, 10, 101, 1000, e.epoch());
  (void)bytes;
  assert(e.on_report(1, NativeReport::fill, 4, 100, 1));
  assert(e.on_report(1, NativeReport::ack));
  assert(e.find(1)->filled == 4);
  assert(!e.on_report(1, NativeReport::fill, 4, 100, 1));
  e.replace(1, 20, 102, 1000, e.epoch());
  e.on_report(1, NativeReport::fill, 6, 101, 2);
  assert(e.find(1)->leaves == 0 && e.find(1)->reserved_quantity == 14);
  e.on_report(1, NativeReport::replace_ack);
  assert(e.find(1)->leaves == 14 && e.find(1)->price == 102);
  e.on_report(1, NativeReport::fill, 14, 102, 3);
  e.invariants();
  const auto a = e.instrument(1).accounts[0];
  assert(a.position == 24 && a.cash == -2434 && a.cost == 2434);
  e.submit(2, 1, 0, false, 24, 99, 1000, e.epoch());
  e.on_report(2, NativeReport::fill, 24, 99, 4);
  const auto flat = e.instrument(1).accounts[0];
  assert(!flat.position && !flat.cost && flat.realized == -58 &&
         flat.cash == -58);
  e.invariants();
  for (std::uint64_t i = 3; i < 400; ++i) {
    e.submit(i, 1, 0, true, 1, 100, 1000, e.epoch());
    e.on_report(i, NativeReport::reject);
  }
  assert(!e.find(1));
  assert(!e.on_report(1, NativeReport::fill, 4, 100, 1));
  rejected([&] { e.on_report(1, NativeReport::fill, 5, 100, 1); });
  assert(!e.armed());
}
void risk_tests() {
  Directory d;
  auto l = limits();
  l.position = 10;
  ExecutionEngine e(d.path, l, {}, true);
  ready(e);
  e.submit(1, 1, 0, true, 10, 99, 1000, e.epoch());
  rejected([&] { e.submit(2, 1, 0, true, 1, 99, 1000, e.epoch()); });
  rejected([&] {
    e.submit(2, 1, 1, false, 1, 99, 1000, e.epoch());
  }); // self cross across strategies
  rejected([&] { e.submit(2, 1, 0, false, 1, 106, 1000, e.epoch()); });
  rejected([&] { e.submit(2, 1, 0, false, 1, 101, 1'000'002'000, e.epoch()); });
  rejected([&] { e.submit(2, 1, 0, false, 1, 101, 1000, e.epoch() + 1); });
  e.request_stop();
  rejected([&] { e.submit(2, 1, 0, false, 1, 101, 1000, e.epoch()); });
  e.kill();
  assert(!e.armed());
}
void durable_recovery(Durability mode) {
  Directory d;
  JournalOptions options;
  options.profile = mode;
  options.preallocate = options.coalesce_ready = true;
  std::uint64_t original_epoch{};
  {
    ExecutionEngine e(d.path, limits(), options);
    e.seed(1, 1, false, 10, 101);
    e.seed(2, 1, true, 10, 99);
    ready(e);
    original_epoch = e.epoch();
    auto buy = e.submit(3, 1, 0, true, 10, 101, 1000, e.epoch());
    e.route_order(buy, e.epoch());
    e.publish();
    auto sell = e.submit(4, 1, 0, false, 10, 99, 1000, e.epoch());
    e.route_order(sell, e.epoch());
    e.publish();
    e.snapshot(d.path / "snapshot");
    const auto jm = e.journal_metrics();
    assert(jm.durable == jm.accepted);
    assert(e.instrument(1).accounts[0].cash == -20);
    e.invariants();
    rejected([&] { ExecutionEngine second(d.path, limits(), options); });
    e.close();
  }
  {
    ExecutionEngine e(d.path, limits(), options);
    assert(!e.armed() && e.epoch() == original_epoch + 1);
    assert(e.instrument(1).accounts[0].cash == -20 && e.execution_count() == 2);
    e.reconcile();
    e.mark(1, 100, 1000);
    e.set_session(true);
    e.arm();
    e.invariants();
    e.close();
  }
  Directory restored;
  restore_journal_snapshot(d.path / "snapshot",
                           restored.path / "execution.wal");
  ExecutionEngine e(restored.path, limits(), options);
  assert(!e.armed() && e.instrument(1).accounts[0].cash == -20 &&
         e.execution_count() == 2);
  e.reconcile();
  e.invariants();
}
void quota() {
  Directory d;
  JournalOptions options;
  options.max_records = 8;
  ExecutionEngine e(d.path, limits(), options); // three config + restart
  e.mark(1, 100, 1000);
  e.set_session(true);
  e.reconcile();
  e.arm();
  rejected([&] { e.submit(1, 1, 0, true, 1, 100, 1000, e.epoch()); });
  assert(!e.armed() && !e.find(1));
}
void venue_replace_cancel() {
  Directory d;
  ExecutionEngine e(d.path, limits(), {}, true);
  ready(e);
  auto order = e.submit(1, 1, 0, true, 10, 99, 1000, e.epoch());
  e.route_order(order, e.epoch());
  e.publish();
  assert(e.find(1)->acknowledged);
  e.replace(1, 20, 100, 1000, e.epoch());
  e.route_replace(1, e.epoch());
  assert(e.find(1)->leaves == 20 && e.find(1)->price == 100 &&
         !e.find(1)->replacing);
  e.cancel(1, 1000, e.epoch());
  assert(!e.find(1)->leaves && !e.find(1)->cancel_pending);
  e.invariants();
}
void portfolio_controls() {
  for (unsigned control = 0; control < 5; ++control) {
    Directory d;
    auto l = limits();
    if (control == 0)
      l.gross = 1000;
    if (control == 1)
      l.net = 1000;
    if (control == 2)
      l.strategy_gross = 1000;
    if (control == 3)
      l.outstanding = 1;
    if (control == 4)
      l.submissions = 1;
    ExecutionEngine e(d.path, l, {}, true);
    ready(e);
    e.submit(1, 1, 0, true, 10, 100, 1000, e.epoch());
    rejected([&] { e.submit(2, 1, 0, true, 1, 100, 1000, e.epoch()); });
    assert(e.highest_id() == 1 && e.find(1)->leaves == 10);
  }
  Directory d;
  auto l = limits();
  l.daily_loss = 100;
  ExecutionEngine e(d.path, l, {}, true);
  ready(e);
  e.submit(1, 1, 0, true, 10, 100, 1000, e.epoch());
  e.on_report(1, NativeReport::fill, 10, 100, 1);
  e.mark(1, 90, 1001);
  assert(!e.armed());
  rejected([&] { e.submit(2, 1, 0, true, 1, 90, 1001, e.epoch()); });
  rejected([&] { e.mark(1, INT64_MAX, 1002); });
  assert(e.instrument(1).mark == 90);
}
void invalid_book_keeps_replayable_prefix() {
  Directory d;
  {
    ExecutionEngine e(d.path, limits());
    std::array<std::byte, 36> raw{};
    raw[0] = std::byte{'A'};
    put(raw, 1, 1, 2);
    put(raw, 11, 1, 8);
    raw[19] = std::byte{'B'};
    put(raw, 20, 10, 4);
    std::memcpy(raw.data() + 24, "AAPL    ", 8);
    put(raw, 32, 100, 4);
    const auto prefix = e.sequence();
    rejected([&] { e.ingest(raw); });
    assert(e.sequence() == prefix);
    e.close();
  }
  ExecutionEngine e(d.path, limits());
  assert(e.book().active_orders() == 0);
  e.close();
}
void kill_during_intent_sync() {
  Directory d;
  std::atomic<bool> block{}, entered{}, release{};
  ExecutionEngine e(d.path, limits(), {}, false, [&](const char *stage, auto) {
    if (std::string_view(stage) == "before_sync" && block.load()) {
      entered.store(true);
      while (!release.load())
        std::this_thread::yield();
    }
  });
  ready(e);
  block.store(true);
  auto bytes = e.submit(1, 1, 0, true, 10, 100, 1000, e.epoch());
  std::thread kill([&] {
    while (!entered.load())
      std::this_thread::yield();
    e.request_stop();
    release.store(true);
  });
  rejected([&] { e.route_order(bytes, e.epoch()); });
  kill.join();
  assert(!e.find(1)->routed && e.find(1)->leaves == 10 && !e.armed());
  e.reconcile();
  assert(e.find(1)->leaves == 0);
  e.close();
}
void pending_modification_recovery() {
  for (bool replacement : {false, true}) {
    Directory d;
    {
      ExecutionEngine e(d.path, limits());
      ready(e);
      const auto bytes = e.submit(1, 1, 0, true, 10, 99, 1000, e.epoch());
      e.route_order(bytes, e.epoch());
      e.publish();
      if (replacement)
        e.replace(1, 20, 100, 1000, e.epoch());
      else
        e.request_cancel(1, 1000, e.epoch());
      e.barrier();
      e.close();
    }
    ExecutionEngine e(d.path, limits());
    assert(e.find(1)->unknown);
    e.reconcile();
    assert(e.find(1)->leaves == 10 && !e.find(1)->replacing &&
           !e.find(1)->cancel_pending);
    assert(e.instrument(1).accounts[0].position == 0);
    e.close();
  }
}
void market_expiring_during_sync() {
  Directory d;
  std::atomic<bool> delay{};
  ExecutionEngine e(d.path, limits(), {}, false, [&](const char *stage, auto) {
    if (std::string_view(stage) == "before_sync" && delay.exchange(false))
      std::this_thread::sleep_for(std::chrono::milliseconds(1100));
  });
  ready(e);
  delay.store(true);
  const auto bytes = e.submit(1, 1, 0, true, 10, 100, 1000, e.epoch());
  rejected([&] { e.route_order(bytes, e.epoch()); });
  assert(!e.find(1)->routed && e.find(1)->leaves == 10);
  e.reconcile();
  assert(e.find(1)->leaves == 0);
  e.close();
}
} // namespace
int main() {
  lifecycle();
  risk_tests();
  quota();
  venue_replace_cancel();
  portfolio_controls();
  invalid_book_keeps_replayable_prefix();
  kill_during_intent_sync();
  pending_modification_recovery();
  market_expiring_during_sync();
  for (auto mode :
       {Durability::strict, Durability::group, Durability::asynchronous})
    durable_recovery(mode);
}
