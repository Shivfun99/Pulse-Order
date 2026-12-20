#pragma once
#include "pulsebook/bench/options.hpp"
#include "pulsebook/bench/spsc_queue.hpp"
#include "pulsebook/bench/statistics.hpp"
#include "pulsebook/production/execution_engine.hpp"
#include "pulsebook/production/native_standby.hpp"
#include "pulsebook/replay/reference_book.hpp"
#include <cmath>
#include <csignal>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sched.h>
#include <sys/resource.h>

namespace pulsebook::production {
namespace execution_cli {
struct Options {
  std::filesystem::path output, state, restore, commands;
  std::string mode{"strict"}, fault;
  std::uint64_t count{1000}, max_records{1'000'000};
  std::int64_t loss_limit{1'000'000};
  double rate{};
  unsigned batch{1}, journal_batch{64}, group_window_us{100};
  int cpu{-1}, producer_cpu{-1};
  bool recover{}, reconcile{}, snapshot{}, replica{}, trace{}, preallocate{true};
};
inline void pin(int cpu) {
  if (cpu < 0)
    return;
  cpu_set_t set;
  CPU_ZERO(&set);
  if (cpu >= CPU_SETSIZE)
    throw std::runtime_error("native CPU bound");
  CPU_SET(cpu, &set);
  if (sched_setaffinity(0, sizeof(set), &set))
    throw std::runtime_error("native CPU affinity");
}
inline Options parse(int argc, char **argv) {
  Options o;
  for (int i = 2; i < argc; ++i) {
    const std::string key = argv[i];
    if (key == "--recover") {
      o.recover = true;
      continue;
    }
    if (key == "--reconcile") {
      o.reconcile = true;
      continue;
    }
    if (key == "--snapshot") {
      o.snapshot = true;
      continue;
    }
    if (key == "--replica") {
      o.replica = true;
      continue;
    }
    if (key == "--trace") {
      o.trace = true;
      continue;
    }
    if (key == "--no-preallocate") {
      o.preallocate = false;
      continue;
    }
    if (++i == argc)
      throw std::runtime_error("missing native option value");
    const std::string value = argv[i];
    if (key == "--output")
      o.output = value;
    else if (key == "--state-dir")
      o.state = value;
    else if (key == "--restore")
      o.restore = value;
    else if (key == "--commands")
      o.commands = value;
    else if (key == "--mode")
      o.mode = value;
    else if (key == "--fault")
      o.fault = value;
    else if (key == "--count")
      o.count = bench::number<std::uint64_t>(value);
    else if (key == "--max-records")
      o.max_records = bench::number<std::uint64_t>(value);
    else if (key == "--loss-limit")
      o.loss_limit = bench::number<std::int64_t>(value);
    else if (key == "--rate")
      o.rate = bench::number<double>(value);
    else if (key == "--batch")
      o.batch = bench::number<unsigned>(value);
    else if (key == "--journal-batch")
      o.journal_batch = bench::number<unsigned>(value);
    else if (key == "--group-window-us")
      o.group_window_us = bench::number<unsigned>(value);
    else if (key == "--cpu")
      o.cpu = bench::number<int>(value);
    else if (key == "--producer-cpu")
      o.producer_cpu = bench::number<int>(value);
    else
      throw std::runtime_error("unknown native option: " + key);
  }
  if (o.output.empty() || !o.count || o.count > 1'000'000 || !o.batch ||
      o.batch > 64 || !o.journal_batch || o.journal_batch > 256 ||
      o.group_window_us > 1000000 || !std::isfinite(o.rate) || o.rate < 0 ||
      o.rate > 1'000'000 ||
      (o.mode != "memory" && o.mode != "strict" && o.mode != "group" &&
       o.mode != "async"))
    throw std::runtime_error("native execution option bound");
  if (o.state.empty())
    o.state = o.output / "state";
  return o;
}
inline void private_directory(const std::filesystem::path &path) {
  if (!std::filesystem::exists(path)) {
    std::filesystem::create_directories(path);
    if (chmod(path.c_str(), 0700))
      throw std::runtime_error("native directory mode");
  }
  struct stat info{};
  if (lstat(path.c_str(), &info) || !S_ISDIR(info.st_mode) ||
      info.st_uid != getuid() || (info.st_mode & 077))
    throw std::runtime_error("native private owned directory required");
}
inline std::vector<std::byte> itch(char type, unsigned locate,
                                   std::uint64_t reference = 0, char side = 'B',
                                   std::uint32_t quantity = 0,
                                   std::uint32_t price = 0) {
  std::vector<std::byte> raw(replay::itch_message_size(type));
  raw[0] = static_cast<std::byte>(type);
  put(raw, 1, locate, 2);
  if (type == 'R' || type == 'H')
    std::memcpy(raw.data() + 11, "AAPL    ", 8);
  if (type == 'H')
    raw[19] = std::byte{'T'};
  if (type == 'S')
    raw[11] = std::byte{'Q'};
  if (type == 'A') {
    put(raw, 11, reference, 8);
    raw[19] = static_cast<std::byte>(side);
    put(raw, 20, quantity, 4);
    std::memcpy(raw.data() + 24, "AAPL    ", 8);
    put(raw, 32, price, 4);
  }
  return raw;
}
struct Tick {
  std::uint64_t index{}, due{}, enqueued{};
};
struct QueueWindow {
  std::uint64_t elapsed_ns{}, offered{}, completed{}, occupancy{},
      oldest_pending_ns{};
};
struct JournalTrace {
  std::uint64_t sequence{}, time{};
  unsigned stage{};
};
struct TickTrace {
  std::uint64_t index{}, due{}, began{}, first_record{}, intent_record{},
      last_record{}, published{};
};
struct FeedPacket {
  std::array<std::byte, 80> bytes{};
  std::size_t size{};
  std::span<const std::byte> span() const {
    return std::span(bytes).first(size);
  }
};
inline FeedPacket mold(std::uint64_t sequence,
                       std::span<const std::byte> raw = {}) {
  FeedPacket packet;
  std::memcpy(packet.bytes.data(), "LOCAL00001", 10);
  put(packet.bytes, 10, sequence, 8);
  put(packet.bytes, 18, raw.empty() ? 0 : 1, 2);
  packet.size = 20;
  if (!raw.empty()) {
    if (raw.size() > 56)
      throw std::runtime_error("native fixture record bound");
    put(packet.bytes, 20, raw.size(), 2);
    std::copy(raw.begin(), raw.end(), packet.bytes.begin() + 22);
    packet.size += 2 + raw.size();
  }
  return packet;
}
inline std::array<std::byte, 36> tick_message(std::uint64_t index) {
  std::array<std::byte, 36> raw{};
  raw[0] = std::byte{'A'};
  put(raw, 1, 1, 2);
  put(raw, 11, 1000 + index, 8);
  raw[19] = std::byte{'B'};
  put(raw, 20, 1000, 4);
  std::memcpy(raw.data() + 24, "AAPL    ", 8);
  put(raw, 32, 100, 4);
  return raw;
}
struct Sample {
  Tick tick;
  std::uint64_t began{}, ready{}, routed{};
  wire::WireMessage order{};
};
inline void state_json(std::ostream &out, const ExecutionEngine &engine) {
  out << "\"epoch\":" << engine.epoch()
      << ",\"armed\":" << (engine.armed() ? "true" : "false")
      << ",\"sequence\":" << engine.sequence()
      << ",\"executions\":" << engine.execution_count()
      << ",\"book_active_orders\":" << engine.book().active_orders()
      << ",\"book_instruments\":" << engine.book().instruments()
      << ",\"next_feed_sequence\":" << engine.feed_sequence()
      << ",\"highest_id\":" << engine.highest_id() << ",\"orders\":[";
  bool first = true;
  for (const auto &o : engine.orders())
    if (o.id && o.active()) {
      if (!first)
        out << ',';
      first = false;
      out << "{\"id\":" << o.id << ",\"leaves\":" << o.leaves
          << ",\"filled\":" << o.filled
          << ",\"unknown\":" << (o.unknown ? "true" : "false")
          << ",\"reserved_quantity\":" << o.reserved_quantity << '}';
    }
  out << "],\"accounts\":[";
  first = true;
  for (const auto &value : engine.instruments()) {
    if (!value.id)
      continue;
    const auto *i = &value;
    const auto id = i->id;
    for (unsigned s = 0; s < 16; ++s) {
      const auto &a = i->accounts[s];
      if (s && a.position == 0 && a.cash == 0 && a.cost == 0 && a.realized == 0)
        continue;
      if (!first)
        out << ',';
      first = false;
      out << "{\"instrument\":" << id << ",\"strategy\":" << s
          << ",\"position\":" << a.position << ",\"cash\":" << a.cash
          << ",\"cost\":" << a.cost << ",\"realized\":" << a.realized << '}';
    }
  }
  out << ']';
}
inline int run(const Options &o) {
  private_directory(o.output);
  private_directory(o.state);
  pin(o.cpu);
  JournalOptions jo;
  jo.profile = o.mode == "group"   ? Durability::group
               : o.mode == "async" ? Durability::asynchronous
                                   : Durability::strict;
  jo.max_records = o.max_records;
  jo.coalesce_ready = true;
  jo.batch_size = o.journal_batch;
  jo.group_window = std::chrono::microseconds(o.group_window_us);
  jo.preallocate = o.preallocate;
  ExecutionLimits limits;
  // Explicit benchmark configuration, also persisted and checked on recovery.
  // Same 10000/s admission setting as the Python integrated workload. Higher
  // capacity experiments must change this configuration, not bypass its gates.
  limits.submissions = 10000;
  limits.daily_loss = o.loss_limit;
  if (!o.restore.empty())
    restore_journal_snapshot(o.restore, o.state / "execution.wal",
                             jo.max_records);
  bench::Statistics writes, syncs, journal_queue;
  auto journal_trace =
      o.trace ? std::make_unique<std::array<JournalTrace, 131072>>() : nullptr;
  auto tick_trace =
      o.trace ? std::make_unique<std::array<TickTrace, 131072>>() : nullptr;
  std::size_t journal_trace_count{}, tick_trace_count{};
  std::uint64_t journal_trace_overflow{}, tick_trace_overflow{};
  std::uint64_t write_start{}, sync_start{};
  std::atomic<bool> inject{};
  auto hook = [&](const char *stage, std::uint64_t sequence) {
    const std::string_view name(stage);
    if (inject.load() && name == o.fault)
      ::kill(getpid(), SIGKILL);
    if (name == "before_write")
      write_start = monotonic_ns();
    if (name == "after_write")
      writes.record(monotonic_ns() - write_start);
    if (name == "before_sync")
      sync_start = monotonic_ns();
    if (name == "after_sync")
      syncs.record(monotonic_ns() - sync_start);
    const unsigned code = name == "before_write"  ? 1
                          : name == "after_write" ? 2
                          : name == "before_sync" ? 3
                          : name == "after_sync"  ? 4
                                                  : 0;
    if (journal_trace && code) {
      if (journal_trace_count < journal_trace->size())
        (*journal_trace)[journal_trace_count++] = {sequence, monotonic_ns(),
                                                   code};
      else
        ++journal_trace_overflow;
    }
  };
  auto engine = std::make_unique<ExecutionEngine>(
      o.state, limits, jo, o.mode == "memory", hook,
      [&](const char *stage, std::uint64_t duration) {
        if (std::string_view(stage) == "queue_wait")
          journal_queue.record(duration);
      });
  if (o.recover) {
    if (o.reconcile)
      engine->reconcile();
    engine->invariants();
    std::ofstream output(o.output / "recovery.json");
    output << '{';
    state_json(output, *engine);
    output << "}\n";
    engine->close();
    return 0;
  }
  if (!o.commands.empty()) {
    // Offline differential-test interface. Binary inputs/outputs avoid using
    // the Python reference as part of native execution or its benchmark timer.
    std::ifstream input(o.commands, std::ios::binary);
    if (!input)
      throw std::runtime_error("native command input");
    std::ofstream output(o.output / "commands.bin", std::ios::binary);
    JournalRecord record{};
    std::uint64_t sequence{};
    while (input.read(reinterpret_cast<char *>(record.data()), record.size())) {
      const auto command = decode_record(record, ++sequence);
      const auto p = std::span<const std::byte>(command.payload);
      const auto id = get(p, 0, 8), now = get(p, 32, 8);
      std::uint32_t status = 1;
      try {
        switch (command.kind) {
        case 1:
          engine->mark(get(p, 20, 2), get(p, 8, 8), now);
          break;
        case 2:
          engine->set_session(true);
          engine->reconcile();
          engine->arm();
          break;
        case 3:
          engine->submit(id, get(p, 20, 2), get(p, 22, 2), get(p, 24, 1),
                         get(p, 16, 4), get(p, 8, 8), now, engine->epoch());
          break;
        case 4:
          engine->on_report(id, static_cast<NativeReport>(get(p, 40, 1)),
                            get(p, 16, 4), get(p, 8, 8), get(p, 48, 8));
          break;
        case 5:
          engine->replace(id, get(p, 16, 4), get(p, 8, 8), now,
                          engine->epoch());
          break;
        case 6:
          engine->request_cancel(id, now, engine->epoch());
          break;
        case 7:
          engine->kill();
          break;
        default:
          throw std::runtime_error("native check command type");
        }
        engine->publish();
        PublishedExecution response;
        while (engine->pop_execution(response)) {
        }
      } catch (const std::runtime_error &) {
        status = 2;
      }
      JournalEvent result{};
      result.kind = status;
      result.size = 56;
      FinancialAccount a{};
      try {
        if (get(p, 22, 2) < 16)
          a = engine->instrument(get(p, 20, 2)).accounts[get(p, 22, 2)];
      } catch (const std::runtime_error &) {
      }
      put(result.payload, 0, a.position, 8);
      put(result.payload, 8, a.cash, 8);
      put(result.payload, 16, a.cost, 8);
      put(result.payload, 24, a.realized, 8);
      const auto *order = engine->find(id);
      if (order) {
        put(result.payload, 32, order->leaves, 4);
        put(result.payload, 36, order->filled, 4);
        put(result.payload, 40, order->reserved_quantity, 4);
        put(result.payload, 44, order->reserved_price, 8);
      }
      put(result.payload, 52, engine->execution_count(), 4);
      const auto encoded = encode_record(sequence, result);
      output.write(reinterpret_cast<const char *>(encoded.data()),
                   encoded.size());
    }
    if (!input.eof() || input.gcount())
      throw std::runtime_error("native commands truncated");
    if (!output)
      throw std::runtime_error("native command results");
    engine->close();
    return 0;
  }
  if (engine->highest_id())
    throw std::runtime_error("benchmark requires fresh state");
  engine->seed(1, 1, false, static_cast<std::uint32_t>(o.count * 10), 101);
  engine->seed(2, 1, true, static_cast<std::uint32_t>(o.count * 10), 99);
  auto feed_input = [&](std::span<const std::byte> raw) {
    return engine->receive(0, mold(engine->feed_sequence(), raw).span(),
                           monotonic_ns());
  };
  feed_input(itch('R', 1));
  feed_input(itch('H', 1));
  feed_input(itch('S', 0));
  for (unsigned i = 0; i < 10; ++i)
    feed_input(itch('A', 1, i + 1, i % 2 ? 'B' : 'S', i % 2 ? 1000 : 10,
                    i % 2 ? 100 - i / 2 : 101 + i / 2));
  engine->receive(1, mold(engine->feed_sequence()).span(), monotonic_ns());
  engine->mark(1, 100, monotonic_ns());
  engine->reconcile();
  engine->arm();
  replay::ReferenceBook reference;
  reference.apply([&] {
    replay::ItchEvent e;
    replay::decode_itch(itch('R', 1), e);
    return e;
  }());
  // Seed independent reference from raw inputs, not from native internal state.
  for (auto raw : {itch('H', 1), itch('S', 0)}) {
    replay::ItchEvent e;
    replay::decode_itch(raw, e);
    reference.apply(e);
  }
  for (unsigned i = 0; i < 10; ++i) {
    auto raw = itch('A', 1, i + 1, i % 2 ? 'B' : 'S', i % 2 ? 1000 : 10,
                    i % 2 ? 100 - i / 2 : 101 + i / 2);
    replay::ItchEvent e;
    replay::decode_itch(raw, e);
    reference.apply(e);
  }
  auto queue = std::make_unique<bench::SpscQueue<Tick, 8192>>();
  const auto first_feed_sequence = engine->feed_sequence();
  std::unique_ptr<NativeStandby> standby;
  std::atomic<bool> replica_stop{}, replica_failed{};
  ReplicaProgress replica_progress{};
  std::exception_ptr replica_error;
  std::jthread replica_worker;
  if (o.replica && o.mode != "memory") {
    private_directory(o.state / "standby");
    standby = std::make_unique<NativeStandby>(
        o.state, o.state / "standby", 15'000'000'000ULL, jo.max_records);
    replica_worker = std::jthread([&](std::stop_token token) {
      try {
        for (;;) {
          replica_progress = standby->poll();
          if ((replica_stop.load() || token.stop_requested()) &&
              replica_progress.caught_up)
            break;
          if (replica_progress.caught_up)
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
        }
      } catch (...) {
        replica_error = std::current_exception();
        replica_failed.store(true);
        engine->request_stop();
      }
    });
  }
  std::atomic<bool> done{}, abort{};
  std::atomic<std::uint64_t> offered{}, rejected{}, high_water{},
      offer_finished{};
  bench::Statistics ready, fill, queue_fill, wait, age, service, risk, oms,
      encoding, matching, accounting, enqueue, durable_wait, publication, hedge;
  auto windows = std::make_unique<std::array<QueueWindow, 86402>>();
  const auto epoch = monotonic_ns() + 1'000'000;
  std::exception_ptr producer_error;
  std::jthread producer([&](std::stop_token token) {
    try {
      pin(o.producer_cpu);
      for (std::uint64_t i = 0;
           i < o.count && !abort.load() && !token.stop_requested(); ++i) {
        const auto due =
            o.rate ? epoch + static_cast<std::uint64_t>(i * 1e9 / o.rate)
                   : monotonic_ns();
        if (o.rate)
          std::this_thread::sleep_until(std::chrono::steady_clock::time_point(
              std::chrono::nanoseconds(due)));
        Tick tick{i, due, monotonic_ns()};
        ++offered;
        if (!o.rate) {
          while (!queue->push(tick) && !abort.load() && !token.stop_requested())
            std::this_thread::yield();
        } else if (!queue->push(tick)) {
          ++rejected;
          continue;
        }
        high_water.store(
            std::max<std::uint64_t>(high_water.load(), queue->occupancy()));
      }
    } catch (...) {
      producer_error = std::current_exception();
    }
    offer_finished.store(monotonic_ns());
    done.store(true);
  });
  std::uint64_t completed{}, reference_checks{}, last_progress{}, max_rss{};
  std::uint64_t last_window{}, last_completion{}, backlog_at_offer_end{};
  std::size_t window_count{};
  bool observed_offer_end{};
  std::uint64_t published_fills{}, published_acks{};
  auto consume = [&] {
    PublishedExecution response;
    while (engine->pop_execution(response)) {
      if ((o.mode == "strict" || o.mode == "group") && !response.durable)
        throw std::runtime_error(
            "execution published before required durability");
      if (response.kind == NativeReport::ack)
        ++published_acks;
      else if (response.kind == NativeReport::fill) {
        if (response.quantity != 10 || !response.execution)
          throw std::runtime_error("invalid native published fill");
        ++published_fills;
      } else
        throw std::runtime_error("unexpected native benchmark response");
    }
  };
  std::array<Sample, 64> batch{};
  std::array<std::uint64_t, 64> first_records{}, intent_records{};
  std::thread snapshot_worker;
  std::atomic<bool> snapshot_busy{};
  std::exception_ptr snapshot_error;
  std::vector<SnapshotMetrics> snapshots;
  std::vector<std::filesystem::path> snapshot_paths;
  snapshots.reserve(1500);
  std::uint64_t last_snapshot{};
  std::uint64_t control_injections{};
  const auto start = monotonic_ns();
  const auto journal_start = engine->journal_metrics();
  struct rusage usage_start{};
  getrusage(RUSAGE_SELF, &usage_start);
  inject.store(true);
  std::string failure;
  try {
    while (!done.load() || queue->occupancy()) {
      if (replica_failed.load())
        throw std::runtime_error("native replica failed; admission halted");
      unsigned size{};
      // Low load does not wait to fill a group; burst arrivals amortize commit.
      while (size < o.batch && queue->pop(batch[size].tick))
        ++size;
      if (!size) {
        std::this_thread::yield();
        continue;
      }
      for (unsigned j = 0; j < size; ++j) {
        auto &sample = batch[j];
        sample.began = monotonic_ns();
        first_records[j] = engine->sequence() + 1;
        wait.record(sample.began - sample.tick.enqueued);
        age.record(sample.began - sample.tick.due);
        const auto raw = tick_message(sample.tick.index);
        const auto arrival = o.rate ? sample.tick.enqueued : monotonic_ns();
        engine->receive(1, mold(engine->feed_sequence()).span(), arrival);
        const auto decision = engine->receive(
            0, mold(first_feed_sequence + sample.tick.index, raw).span(),
            arrival);
        if (decision.signal != Signal::buy || decision.quantity != 10 ||
            decision.limit_price_ticks != 101)
          throw std::runtime_error(
              "native strategy did not generate expected order");
        engine->mark(1, 100, arrival);
        const auto before = engine->timing();
        sample.order = engine->submit(engine->highest_id() + 1, 1, 0, true, 10,
                                      101, monotonic_ns(), engine->epoch());
        const auto after = engine->timing();
        risk.record(after.risk_ns - before.risk_ns);
        oms.record(after.oms_ns - before.oms_ns);
        encoding.record(after.encoding_ns - before.encoding_ns);
        enqueue.record(after.enqueue_ns - before.enqueue_ns);
        sample.ready = monotonic_ns();
        intent_records[j] = engine->sequence();
        ready.record(sample.ready - sample.began);
      }
      // route_order already waits for a single intent. A multi-order group
      // seals all intents together before any route, avoiding extra syncs.
      if (size > 1)
        engine->barrier();
      for (unsigned j = 0; j < size; ++j) {
        const auto before = engine->timing();
        engine->route_order(batch[j].order, engine->epoch());
        const auto after = engine->timing();
        matching.record(after.matching_ns - before.matching_ns);
        accounting.record(after.accounting_ns - before.accounting_ns);
      }
      const auto before_publish = engine->timing();
      engine->publish();
      const auto committed = monotonic_ns();
      if (tick_trace)
        for (unsigned j = 0; j < size; ++j) {
          if (tick_trace_count < tick_trace->size())
            (*tick_trace)[tick_trace_count++] = {batch[j].tick.index,
                                                 batch[j].tick.due,
                                                 batch[j].began,
                                                 first_records[j],
                                                 intent_records[j],
                                                 engine->sequence(),
                                                 committed};
          else
            ++tick_trace_overflow;
        }
      consume();
      publication.record(engine->timing().publication_ns -
                         before_publish.publication_ns);
      durable_wait.record(engine->timing().durability_wait_ns -
                          before_publish.durability_wait_ns);
      for (unsigned j = 0; j < size; ++j) {
        fill.record(committed - batch[j].began);
        queue_fill.record(committed - batch[j].tick.due);
        service.record(committed - batch[j].began);
      }
      const auto hedge_start = monotonic_ns();
      for (unsigned j = 0; j < size; ++j) {
        batch[j].order =
            engine->submit(engine->highest_id() + 1, 1, 0, false, 10, 99,
                           monotonic_ns(), engine->epoch());
      }
      if (size > 1)
        engine->barrier();
      for (unsigned j = 0; j < size; ++j)
        engine->route_order(batch[j].order, engine->epoch());
      engine->publish();
      consume();
      hedge.record(monotonic_ns() - hedge_start);
      completed += size;
      last_completion = monotonic_ns();
      if (done.load() && !observed_offer_end) {
        backlog_at_offer_end = queue->occupancy();
        observed_offer_end = true;
      }
      if (last_completion - start - last_window >= 1'000'000'000ULL &&
          window_count < windows->size()) {
        Tick oldest{};
        const auto oldest_ns =
            queue->peek(oldest) ? last_completion - oldest.due : 0;
        (*windows)[window_count++] = {last_completion - start, offered.load(),
                                      completed, queue->occupancy(), oldest_ns};
        last_window = last_completion - start;
      }
      const auto &account = engine->instrument(1).accounts[0];
      if (account.position ||
          account.cash != -static_cast<std::int64_t>(20 * completed) ||
          account.realized != account.cash || account.cost ||
          engine->execution_count() != 2 * completed ||
          published_fills != 2 * completed || published_acks != 2 * completed)
        throw std::runtime_error("native independent financial invariant");
      engine->invariants();
      // Reference work is outside tick-to-fill; queue-inclusive measurements
      // retain its consumer cost. Every offered/accepted tick is accounted for.
      for (unsigned j = 0; j < size; ++j) {
        replay::ItchEvent event;
        replay::decode_itch(tick_message(batch[j].tick.index), event);
        reference.apply(event);
      }
      if (monotonic_ns() - last_progress > 10'000'000'000ULL) {
        reference.compare(engine->book());
        ++reference_checks;
        struct rusage usage{};
        getrusage(RUSAGE_SELF, &usage);
        max_rss =
            std::max(max_rss, static_cast<std::uint64_t>(usage.ru_maxrss));
        std::ofstream progress(o.output / "progress.json");
        progress << "{\"completed\":" << completed
                 << ",\"offered\":" << offered.load()
                 << ",\"rejected\":" << rejected.load()
                 << ",\"backlog\":" << queue->occupancy()
                 << ",\"elapsed_seconds\":" << (monotonic_ns() - start) / 1e9
                 << ",\"rss_kib\":" << max_rss << "}\n";
        last_progress = monotonic_ns();
      }
      if (o.snapshot && o.mode != "memory" &&
          monotonic_ns() - start - last_snapshot >= 60'000'000'000ULL &&
          !snapshot_busy.load()) {
        engine->kill();
        engine->reconcile();
        engine->arm();
        ++control_injections;
        if (snapshot_worker.joinable())
          snapshot_worker.join();
        if (snapshot_error)
          std::rethrow_exception(snapshot_error);
        const auto path =
            o.state / ("checkpoint_" + std::to_string(completed) + ".snapshot");
        snapshot_busy.store(true);
        snapshot_worker = std::thread([&, path] {
          try {
            snapshots.push_back(
                journal_snapshot(engine->snapshot_journal(), path, hook));
            snapshot_paths.push_back(path);
            // Only names created by this run are retired. Keep two complete
            // durable prefixes plus the authoritative bounded WAL.
            if (snapshot_paths.size() > 2)
              std::filesystem::remove(
                  snapshot_paths[snapshot_paths.size() - 3]);
          } catch (...) {
            snapshot_error = std::current_exception();
          }
          snapshot_busy.store(false);
        });
        last_snapshot = monotonic_ns() - start;
      }
    }
    if (producer_error)
      std::rethrow_exception(producer_error);
    reference.compare(engine->book());
    ++reference_checks;
    if (o.snapshot)
      engine->snapshot(o.state / "execution.snapshot");
  } catch (const std::exception &error) {
    failure = error.what();
    abort.store(true);
    engine->request_stop();
  }
  abort.store(true);
  producer.join();
  inject.store(false);
  if (snapshot_worker.joinable())
    snapshot_worker.join();
  if (snapshot_error && failure.empty())
    failure = "background snapshot failed";
  const auto finish = monotonic_ns();
  const auto before_close = engine->journal_metrics();
  const auto totals = engine->timing();
  try {
    engine->close();
  } catch (const std::exception &error) {
    failure = error.what();
  }
  const auto jm =
      engine->journal_metrics(); // writer joined; includes final async flush
  replica_stop.store(true);
  if (replica_worker.joinable())
    replica_worker.join();
  if (replica_error && failure.empty())
    failure = "native replica failed";
  const auto elapsed = (finish - start) / 1e9;
  if (journal_trace) {
    std::ofstream trace(o.output / "journal_trace.csv");
    trace << "sequence,time_ns,stage\n";
    for (std::size_t i = 0; i < journal_trace_count; ++i) {
      const auto &t = (*journal_trace)[i];
      trace << t.sequence << ',' << t.time << ',' << t.stage << '\n';
    }
    std::ofstream ticks(o.output / "tick_trace.csv");
    ticks << "index,due_ns,began_ns,first_record,intent_record,last_record,"
             "published_ns\n";
    for (std::size_t i = 0; i < tick_trace_count; ++i) {
      const auto &t = (*tick_trace)[i];
      ticks << t.index << ',' << t.due << ',' << t.began << ','
            << t.first_record << ',' << t.intent_record << ',' << t.last_record
            << ',' << t.published << '\n';
    }
  }
  std::ofstream queue_csv(o.output / "queue_windows.csv");
  queue_csv << "elapsed_ns,offered,completed,occupancy,oldest_pending_ns\n";
  for (std::size_t i = 0; i < window_count; ++i) {
    const auto &w = (*windows)[i];
    queue_csv << w.elapsed_ns << ',' << w.offered << ',' << w.completed << ','
              << w.occupancy << ',' << w.oldest_pending_ns << '\n';
  }
  std::ofstream csv(o.output / "latency.csv");
  bench::Statistics::header(csv);
  ready.csv(csv, "tick_to_order_ready");
  fill.csv(csv, "tick_to_fill_publication");
  queue_fill.csv(csv, "scheduled_arrival_to_fill");
  wait.csv(csv, "input_queue_wait");
  age.csv(csv, "oldest_event_age_at_dequeue");
  service.csv(csv, "engine_service");
  risk.csv(csv, "risk_reservation");
  oms.csv(csv, "oms_intent_transition");
  encoding.csv(csv, "order_encoding");
  matching.csv(csv, "matching");
  accounting.csv(csv, "execution_accounting");
  enqueue.csv(csv, "intent_journal_enqueue");
  writes.csv(csv, "journal_write_batch");
  syncs.csv(csv, "fdatasync_batch");
  journal_queue.csv(csv, "journal_queue_wait");
  durable_wait.csv(csv, "publication_durable_wait_batch");
  publication.csv(csv, "publication_batch");
  hedge.csv(csv, "hedge_batch");
  fill.raw((o.output / "tick_to_fill_ns.bin").string());
  queue_fill.raw((o.output / "scheduled_to_fill_ns.bin").string());
  struct rusage usage{};
  getrusage(RUSAGE_SELF, &usage);
  const bool ok = failure.empty() && !rejected.load() && completed == o.count;
  std::ofstream report(o.output / "native_execution.json");
  report << std::setprecision(14) << "{\"status\":\"" << (ok ? "PASS" : "FAIL")
         << "\",\"mode\":\"" << o.mode
         << "\",\"scope\":\"native local simulated venue; MoldUDP64 A/B "
            "arbitration, ITCH, book, strategy, portfolio risk, OMS, 48-byte "
            "encoding, matching, accounting and one binary WAL; no Python per "
            "order\""
         << ",\"durable_publication\":"
         << (o.mode == "strict" || o.mode == "group" ? "true" : "false")
         << ",\"async_contract\":\"intent is durable before route; execution "
            "publication can precede sync; restart gates and reconciles local "
            "deterministic venue; not power-loss validation\""
         << ",\"requested\":" << o.count << ",\"offered\":" << offered.load()
         << ",\"rejected\":" << rejected.load()
         << ",\"completed\":" << completed << ",\"rate\":" << o.rate
         << ",\"batch\":" << o.batch << ",\"elapsed_seconds\":" << elapsed
         << ",\"journal_batch\":" << o.journal_batch
         << ",\"group_window_us\":" << o.group_window_us
         << ",\"preallocate\":" << (o.preallocate ? "true" : "false")
         << ",\"loss_limit_ticks\":" << o.loss_limit
         << ",\"max_journal_records\":" << o.max_records
         << ",\"achieved_ticks_per_second\":" << completed / elapsed
         << ",\"submitted_orders\":" << engine->highest_id() - 2
         << ",\"completed_hedged_orders\":" << completed * 2
         << ",\"queue_capacity\":8192,\"queue_high_water\":"
         << high_water.load() << ",\"remaining_queue\":" << queue->occupancy()
         << ",\"backlog_at_offer_end\":" << backlog_at_offer_end
         << ",\"drain_ns_after_offer_end\":"
         << (last_completion > offer_finished.load()
                 ? last_completion - offer_finished.load()
                 : 0)
         << ",\"queue_window_samples\":" << window_count
         << ",\"trace\":{\"enabled\":" << (o.trace ? "true" : "false")
         << ",\"journal_overflow\":" << journal_trace_overflow
         << ",\"tick_overflow\":" << tick_trace_overflow << '}'
         << ",\"published_fills\":" << published_fills
         << ",\"published_acks\":" << published_acks
         << ",\"rss_kib\":" << usage.ru_maxrss
         << ",\"cpu_seconds\":"
         << (usage.ru_utime.tv_sec - usage_start.ru_utime.tv_sec +
             usage.ru_stime.tv_sec - usage_start.ru_stime.tv_sec +
             (usage.ru_utime.tv_usec - usage_start.ru_utime.tv_usec +
              usage.ru_stime.tv_usec - usage_start.ru_stime.tv_usec) / 1e6)
         << ",\"processes\":1,\"reference_checks\":" << reference_checks
         << ",\"background_snapshots\":" << snapshots.size()
         << ",\"kill_reconcile_rearm_injections\":" << control_injections
         << ",\"replica\":{\"enabled\":" << (standby ? "true" : "false")
         << ",\"observed_records\":" << replica_progress.mirrored
         << ",\"caught_up\":" << (replica_progress.caught_up ? "true" : "false")
         << ",\"failed\":" << (replica_failed.load() ? "true" : "false")
         << ",\"authority\":\"original shared-storage WAL under flock; mirror "
            "is not a durability quorum\"}"
         << ",\"journal\":{\"accepted\":" << jm.accepted
         << ",\"written\":" << jm.written << ",\"durable\":" << jm.durable
         << ",\"high_water\":" << jm.high_water
         << ",\"rejected\":" << jm.rejected
         << ",\"syncs\":" << jm.synchronizations
         << ",\"write_ns\":" << jm.write_ns << ",\"sync_ns\":" << jm.sync_ns
         << ",\"queue_wait_ns\":" << jm.queue_wait_ns
         << ",\"max_queue_wait_ns\":" << jm.max_queue_wait_ns
         << ",\"pre_close_durable\":" << before_close.durable
         << ",\"records_during_run\":" << jm.accepted - journal_start.accepted
         << ",\"bytes_during_run\":" << (jm.accepted - journal_start.accepted) * 96
         << ",\"syncs_during_run\":" << jm.synchronizations - journal_start.synchronizations
         << ",\"wait_calls_during_run\":" << jm.wait_calls - journal_start.wait_calls
         << ",\"blocking_waits_during_run\":" << jm.blocking_waits - journal_start.blocking_waits
         << ",\"completion_wakeup_ns\":" << jm.completion_wakeup_ns - journal_start.completion_wakeup_ns
         << ",\"max_completion_wakeup_ns\":" << jm.max_completion_wakeup_ns
         << ",\"preallocated_bytes\":" << jm.preallocated_bytes
         << "},\"timing_total_ns\":{\"risk\":" << totals.risk_ns
         << ",\"matching\":" << totals.matching_ns
         << ",\"accounting\":" << totals.accounting_ns
         << ",\"durability_wait\":" << totals.durability_wait_ns << "},";
  state_json(report, *engine);
  // Error text is emitted to stderr (not interpolated into JSON).
  report << "}\n";
  if (!failure.empty())
    std::cerr << failure << '\n';
  std::cout << "Native execution " << (ok ? "PASS" : "FAIL") << ": "
            << completed << " ticks, " << elapsed << " s; " << o.output << '\n';
  return ok ? 0 : 1;
}
} // namespace execution_cli
inline int production_execution_main(int argc, char **argv) {
  try {
    return execution_cli::run(execution_cli::parse(argc, argv));
  } catch (const std::exception &error) {
    std::cerr << "Native execution: " << error.what() << '\n';
    return 1;
  }
}
} // namespace pulsebook::production
