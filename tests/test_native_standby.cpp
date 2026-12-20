#include "pulsebook/production/native_standby.hpp"
#include <cassert>
#include <fstream>
using namespace pulsebook::production;
template <class F> void rejects(F f) {
  bool caught = false;
  try {
    f();
  } catch (const std::runtime_error &) {
    caught = true;
  }
  assert(caught);
}
int main() {
  char path[] = "/tmp/pulse-standby-XXXXXX";
  const auto p = mkdtemp(path);
  assert(p);
  const std::filesystem::path root = p, source = root / "source",
                              replica = root / "replica";
  std::filesystem::create_directory(source);
  std::filesystem::create_directory(replica);
  chmod(source.c_str(), 0700);
  chmod(replica.c_str(), 0700);
  ExecutionLimits limits;
  JournalOptions options;
  auto primary = std::make_unique<ExecutionEngine>(source, limits, options);
  primary->mark(1, 100, 1000);
  primary->set_session(true);
  primary->reconcile();
  primary->arm();
  primary->submit(1, 1, 0, true, 10, 101, 1000, primary->epoch());
  primary->barrier();
  NativeStandby standby(source, replica, 1000);
  auto progress = standby.poll();
  assert(progress.caught_up && progress.mirrored == primary->sequence());
  const auto now = monotonic_ns();
  rejects(
      [&] { auto competing = standby.promote(limits, options, now + 10000); });
  primary->close();
  primary.reset();
  auto promoted = standby.promote(limits, options, now + 20000);
  assert(!promoted->armed() && promoted->epoch() == 2 &&
         promoted->find(1)->unknown && promoted->find(1)->leaves == 10);
  promoted->reconcile();
  assert(!promoted->find(1)->leaves);
  promoted->close();
  promoted.reset();
  // Whole-prefix replay still validates earlier bytes, and poll detects a
  // changed mirrored boundary immediately rather than promoting the mirror.
  {
    std::fstream file(source / "execution.wal",
                      std::ios::in | std::ios::out | std::ios::binary);
    file.seekg((progress.mirrored - 1) * 96 + 40);
    char value{};
    file.get(value);
    value ^= 1;
    file.seekp((progress.mirrored - 1) * 96 + 40);
    file.put(value);
  }
  rejects([&] { standby.poll(now + 30000); });
  rejects([&] { standby.poll(now + 40000); });
  std::filesystem::remove_all(root);
}
