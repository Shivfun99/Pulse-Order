#pragma once

#include "pulsebook/production/financial_account.hpp"
#include "pulsebook/production/journal_snapshot.hpp"
#include "pulsebook/production/native_feed.hpp"
#include "pulsebook/replay/historical_book.hpp"
#include "pulsebook/sim/price_time_exchange.hpp"
#include "pulsebook/strategy/imbalance_strategy.hpp"
#include "pulsebook/wire/order_packet.hpp"
#include <memory>
#include <vector>

namespace pulsebook::production {

// This owner-thread engine is a local simulated venue, with no live transport.
// All authoritative inputs (including the simulated venue) share ONE WAL. A
// recovered route is replay of that local venue, never a resend to an exchange.
// Startup is always gated until reconcile(), refreshed markets and arm().
struct ExecutionLimits {
  std::int64_t quantity{100}, order_value{1'000'000}, position{1000},
      gross{10'000'000}, net{10'000'000}, strategy_gross{5'000'000},
      outstanding{128}, submissions{100}, cancels{100}, daily_loss{1'000'000},
      collar_bps{500}, stale_ns{1'000'000'000}, executions{1'000'000};
  std::array<std::int64_t, 13> values() const {
    return {quantity,       order_value, position,    gross,   net,
            strategy_gross, outstanding, submissions, cancels, daily_loss,
            collar_bps,     stale_ns,    executions};
  }
  void validate() const {
    for (auto v : values())
      if (v <= 0)
        throw std::runtime_error("invalid native limits");
    if (outstanding > 256 || collar_bps > 10000 || executions > 1'000'000 ||
        quantity > UINT32_MAX || position > 1'000'000'000)
      throw std::runtime_error("native resource bounds");
  }
};
struct ExecutionOrder {
  std::uint64_t id{}, intent_ticket{}, venue_id{}, previous_venue_id{};
  std::uint64_t intent_logical_now{}, intent_created_ns{};
  std::int64_t price{}, filled_value{}, replacement_price{}, reserved_price{};
  std::uint32_t quantity{}, leaves{}, filled{}, replacement_quantity{},
      replace_filled{}, reserved_quantity{};
  std::uint16_t instrument{}, strategy{};
  bool buy{}, acknowledged{}, cancel_pending{}, replacing{}, unknown{},
      routed{};
  bool active() const {
    return leaves || reserved_quantity || cancel_pending || replacing;
  }
};
struct ExecutionIdentity {
  std::uint64_t id{}, execution{};
  std::int64_t price{};
  std::uint32_t quantity{};
};
enum class NativeReport : std::uint8_t {
  ack = 1,
  fill,
  cancel_ack,
  reject,
  replace_ack,
  replace_reject,
  cancel_reject,
  cancel_reduce,
  expire
};
struct EngineInstrument {
  std::uint16_t id{};
  std::int64_t mark{};
  std::uint64_t time{};
  bool live{};
  std::array<FinancialAccount, 16> accounts{};
};
struct ExecutionTiming {
  std::uint64_t risk_ns{}, oms_ns{}, encoding_ns{}, matching_ns{},
      accounting_ns{}, enqueue_ns{}, durability_wait_ns{}, publication_ns{};
};
struct PublishedExecution {
  std::uint64_t id{}, execution{}, journal_ticket{};
  std::int64_t price{};
  std::uint32_t quantity{};
  NativeReport kind{};
  bool durable{};
};

class ExecutionEngine {
  enum Event : std::uint32_t {
    config = 1001,
    restart,
    control,
    market_event,
    itch_event,
    intent,
    route,
    report_event,
    cancel_intent,
    replace_intent,
    seed_event,
    feed_record
  };

public:
  using Hook = BinaryJournal::Hook;
  ExecutionEngine(const std::filesystem::path &directory,
                  ExecutionLimits limits = {}, JournalOptions options = {},
                  bool memory_only = false, Hook hook = {},
                  BinaryJournal::Timing timing = {})
      : limits_(limits), options_(options), owner_(std::this_thread::get_id()),
        hook_(std::move(hook)),
        book_(std::make_unique<replay::HistoricalBook>()) {
    limits_.validate();
    std::size_t slots = 1;
    while (slots < static_cast<std::size_t>(limits.executions) * 2)
      slots *= 2;
    executions_.resize(
        slots); // fixed open-address table; no per-fill allocation
    if (!memory_only) {
      journal_ = std::make_unique<BinaryJournal>(
          directory / "execution.wal", options,
          [this](auto sequence, const auto &event) {
            last_ = sequence;
            apply(event);
          },
          hook_, std::move(timing));
    }
    replaying_ = false;
    if (!last_) {
      const auto values = limits_.values();
      for (unsigned part = 0; part < 3; ++part) {
        auto event = make(config);
        put(event.payload, 0, part, 8);
        for (unsigned j = 0; j < 5 && part * 5 + j < values.size(); ++j)
          put(event.payload, 8 + j * 8, values[part * 5 + j], 8);
        if (part == 2)
          put(event.payload, 32, static_cast<unsigned>(options_.profile), 8);
        append(event);
        apply(event);
      }
    }
    if (config_parts_ != 7)
      throw std::runtime_error("incomplete native configuration");
    auto event = make(restart);
    put(event.payload, 0, epoch_ + 1, 8);
    append(event);
    apply(event);
    barrier();
  }
  ~ExecutionEngine() { stop_.store(true); }
  ExecutionEngine(const ExecutionEngine &) = delete;
  ExecutionEngine &operator=(const ExecutionEngine &) = delete;
  std::uint64_t epoch() const { return epoch_; }
  std::uint64_t highest_id() const { return highest_id_; }
  std::uint64_t execution_count() const { return execution_count_; }
  std::uint64_t sequence() const { return last_; }
  std::uint64_t feed_sequence() const { return feed_.next(); }
  NativeFeed::State feed_state() const { return feed_.state(); }
  bool armed() const { return armed_ && !stop_.load() && !failed_; }
  void request_stop() noexcept { stop_.store(true); }
  const ExecutionTiming &timing() const { return timing_; }
  const ExecutionLimits &limits() const { return limits_; }
  const std::array<EngineInstrument, 64> &instruments() const {
    return instruments_;
  }
  const std::array<ExecutionOrder, 256> &orders() const { return orders_; }
  const ExecutionOrder *find(std::uint64_t id) const {
    for (const auto &o : orders_)
      if (o.id == id && id)
        return &o;
    return nullptr;
  }
  const EngineInstrument &instrument(std::uint16_t id) const {
    for (const auto &value : std::span(instruments_).first(instrument_count_))
      if (value.id == id && id)
        return value;
    throw std::runtime_error("unknown native instrument");
  }
  const replay::HistoricalBook &book() const { return *book_; }
  JournalMetrics journal_metrics() const {
    return journal_ ? journal_->metrics() : JournalMetrics{};
  }
  void barrier() {
    check_owner();
    const auto began = monotonic_ns();
    try {
      if (journal_ && last_)
        journal_->wait_durable(last_);
    } catch (...) {
      failed_ = true;
      stop_.store(true);
      throw;
    }
    timing_.durability_wait_ns += monotonic_ns() - began;
  }
  void close() {
    if (std::this_thread::get_id() != owner_)
      throw std::runtime_error("native close owner");
    stop_.store(true);
    if (closed_)
      return;
    closed_ = true;
    if (journal_)
      journal_->close();
  }
  SnapshotMetrics snapshot(const std::filesystem::path &target) {
    check_owner();
    barrier();
    if (!journal_)
      throw std::runtime_error("memory mode has no durable snapshot");
    // Prefix contains market/book inputs, OMS, accounts AND simulated venue.
    // Copy runs on a separate caller-owned snapshot thread if desired.
    return journal_snapshot(*journal_, target, hook_);
  }
  const BinaryJournal &snapshot_journal() const {
    if (!journal_)
      throw std::runtime_error("memory mode has no journal");
    return *journal_;
  }
  void mark(std::uint16_t id, std::int64_t price, std::uint64_t now,
            bool live = true) {
    check_owner();
    if (!id || price <= 0 || now > INT64_MAX)
      throw std::runtime_error("invalid native market");
    const auto *old = lookup_instrument(id);
    if (old && now < old->time)
      throw std::runtime_error("native market clock regression");
    if (!old && instrument_count_ == instruments_.size())
      throw std::runtime_error("native instrument capacity");
    // Preflight portfolio valuation before persisting a mark. Arithmetic
    // failure cannot poison the WAL or leave only part of a valuation
    // transition applied.
    (void)portfolio_pnl(id, price);
    auto e = make(market_event);
    put(e.payload, 0, id, 2);
    put(e.payload, 8, price, 8);
    put(e.payload, 16, now, 8);
    put(e.payload, 24, live, 1);
    append(e);
    apply(e);
  }
  StrategyDecision ingest(std::span<const std::byte> raw,
                          bool sequenced = false) {
    check_owner();
    replay::ItchEvent decoded;
    if (raw.size() > 56 || !replay::decode_itch(raw, decoded))
      throw std::runtime_error("unsupported native ITCH input");
    if ((decoded.type == 'A' || decoded.type == 'F') &&
        book_->active_orders() >= 4'000'000)
      throw std::runtime_error("native book capacity");
    validate_itch(decoded);
    auto e = make(sequenced ? feed_record : itch_event);
    e.size = raw.size();
    std::copy(raw.begin(), raw.end(), e.payload.begin());
    append(e);
    apply(e);
    StrategyDecision decision;
    if (decoded.book_event() && session_ == 'Q' &&
        book_->symbol(decoded.locate)->trading_state == 'T') {
      FixedL2Book visible;
      if (visible.replace(book_->snapshot(decoded.locate, decoded.timestamp,
                                          decoded.locate)))
        decision = strategy_.evaluate(visible);
    }
    return decision;
  }
  StrategyDecision receive(unsigned channel, std::span<const std::byte> packet,
                           std::uint64_t now) {
    check_owner();
    StrategyDecision decision{};
    try {
      feed_.receive(channel, packet, now, [&](auto sequence, auto raw) {
        if (sequence != feed_.next())
          throw std::runtime_error("native feed/book cursor association");
        decision = ingest(raw, true);
      });
      // Queue waiting cannot make an old arrival fresh again.
      feed_.tick(monotonic_ns());
    } catch (...) {
      failed_ = true;
      stop_.store(true);
      throw;
    }
    return decision;
  }
  void feed_tick(std::uint64_t now) {
    check_owner();
    feed_.tick(now);
  }
  void arm() {
    check_owner();
    if (!reconciled_ || !instrument_count_ || !session_live_ ||
        (feed_enabled_ && !feed_.live()) ||
        portfolio_pnl() <= -limits_.daily_loss)
      throw std::runtime_error(
          "reconcile, live feed/session and market required");
    for (const auto &o : orders_)
      if (o.unknown || o.cancel_pending || o.replacing)
        throw std::runtime_error("unresolved native order");
    auto e = make(control);
    put(e.payload, 0, 1, 1);
    append(e);
    apply(e);
    barrier();
  }
  void set_session(bool live) {
    check_owner();
    auto e = make(control);
    put(e.payload, 0, live ? 4 : 5, 1);
    append(e);
    apply(e);
  }
  void kill() {
    stop_.store(true);
    check_owner();
    auto e = make(control);
    put(e.payload, 0, 2, 1);
    append(e);
    apply(e);
    barrier();
    for (const auto &value : orders_)
      if (value.id && value.leaves && value.routed && !value.unknown &&
          !value.replacing) {
        auto cancellation = make(route);
        put(cancellation.payload, 0, value.id, 8);
        put(cancellation.payload, 8, 1, 1);
        append(cancellation);
        apply(cancellation);
        drain_venue_reports();
      }
    publish();
  }
  // Reconciliation is deliberately restricted to the co-journaled local venue.
  // Never call this against an external venue or interpret absence as proof.
  void reconcile() {
    check_owner();
    stop_.store(true);
    drain_venue_reports();
    for (const auto &value : orders_) {
      if (!value.id || !value.active())
        continue;
      const auto id = value.id;
      const auto *resting = venue_.find(value.venue_id);
      if (!value.routed) {
        if (value.replacing)
          on_report(id, NativeReport::replace_reject);
        if (value.cancel_pending)
          on_report(id, NativeReport::cancel_reject);
        on_report(id, NativeReport::reject);
      } else {
        if (!resting || resting->quantity != value.leaves ||
            resting->price != value.price)
          throw std::runtime_error(
              "native venue/client reconciliation mismatch");
        // This venue is reconstructed from the SAME committed route log. A
        // missing cancel/replace route can therefore be proven unsent locally.
        // Resolve the pending intent as rejected; never send it again.
        if (value.replacing)
          on_report(id, NativeReport::replace_reject);
        if (value.cancel_pending)
          on_report(id, NativeReport::cancel_reject);
      }
    }
    auto e = make(control);
    put(e.payload, 0, 3, 1);
    append(e);
    apply(e);
    barrier();
  }
  wire::WireMessage submit(std::uint64_t id, std::uint16_t instrument_id,
                           std::uint16_t strategy, bool buy,
                           std::uint32_t quantity, std::int64_t price,
                           std::uint64_t now, std::uint64_t epoch) {
    check_owner();
    ExecutionOrder candidate{};
    candidate.id = id;
    candidate.instrument = instrument_id;
    candidate.strategy = strategy;
    candidate.buy = buy;
    candidate.quantity = candidate.leaves = quantity;
    candidate.price = price;
    const auto began = monotonic_ns();
    if (!id || id <= highest_id_ || id > (UINT64_MAX - 2) / 2 || !free_order())
      throw std::runtime_error("native order identifier/capacity");
    risk(candidate, now, epoch, 0);
    rate(now, false, false);
    timing_.risk_ns += monotonic_ns() - began;
    auto e = make(intent);
    pack_order(e, candidate, now);
    if (hook_)
      hook_("before_intent", last_ + 1);
    append(e);
    const auto oms = monotonic_ns();
    apply(e);
    timing_.oms_ns += monotonic_ns() - oms;
    const auto encoding = monotonic_ns();
    wire::WireMessage bytes{};
    wire::OutboundOrderMessage message{};
    message.client_order_id = id;
    message.instrument_id = instrument_id;
    message.quantity = quantity;
    message.price_ticks = price;
    message.side = buy ? wire::Side::buy : wire::Side::sell;
    message.time_in_force = wire::TimeInForce::day;
    if (!wire::encode_order(message, bytes))
      fail("native order encoding");
    timing_.encoding_ns += monotonic_ns() - encoding;
    return bytes;
  }
  void route_order(const wire::WireMessage &bytes, std::uint64_t epoch) {
    check_owner();
    authority(epoch);
    wire::OutboundOrderMessage message{};
    if (wire::decode_order(bytes, message) != wire::DecodeError::none)
      fail("native order decode");
    const auto *o = find(message.client_order_id);
    if (!o || o->routed || o->unknown || o->cancel_pending || o->replacing ||
        !o->leaves || o->price != message.price_ticks ||
        o->quantity != message.quantity ||
        o->instrument != message.instrument_id ||
        o->buy != (message.side == wire::Side::buy) ||
        message.time_in_force != wire::TimeInForce::day ||
        message.order_type != wire::OrderType::limit ||
        message.sequence_number || message.wire_flags || message.order_flags ||
        message.reserved)
      fail("native encoded intent mismatch");
    // A sealed batch may already have durable intents. Waiting for this
    // order's ticket (rather than the latest report) preserves group commit.
    const auto began = monotonic_ns();
    try {
      if (journal_)
        journal_->wait_durable(o->intent_ticket);
    } catch (...) {
      failed_ = true;
      stop_.store(true);
      throw;
    }
    timing_.durability_wait_ns += monotonic_ns() - began;
    if (feed_enabled_)
      feed_.tick(monotonic_ns());
    authority(epoch); // kill/staleness may change while durability blocks
    check_route_freshness(*o);
    if (hook_)
      hook_("after_intent", last_);
    auto e = make(route);
    put(e.payload, 0, o->id, 8);
    append(e);
    apply(e);
    if (hook_)
      hook_("after_route", last_);
    drain_venue_reports();
  }
  void publish() {
    check_owner();
    const auto began = monotonic_ns();
    if (options_.profile != Durability::asynchronous)
      barrier();
    if (staged_count_ > published_.size() - published_count_)
      fail("native execution output queue overload");
    if (hook_)
      hook_("before_publication", last_);
    const auto watermark = journal_ ? journal_->metrics().durable : 0;
    for (std::size_t i = 0; i < staged_count_; ++i) {
      auto response = staged_[i];
      response.durable = journal_ && watermark >= response.journal_ticket;
      published_[(published_head_ + published_count_++) % published_.size()] =
          response;
    }
    staged_count_ = 0;
    ++publications_;
    timing_.publication_ns += monotonic_ns() - began;
  }
  bool pop_execution(PublishedExecution &response) {
    check_owner();
    if (!published_count_)
      return false;
    response = published_[published_head_++];
    published_head_ %= published_.size();
    --published_count_;
    return true;
  }
  void seed(std::uint64_t id, std::uint16_t instrument_id, bool buy,
            std::uint32_t quantity, std::int64_t price) {
    check_owner();
    if (armed() || !id || !instrument_id || id > (UINT64_MAX - 2) / 2 ||
        !quantity || price <= 0)
      throw std::runtime_error("invalid local liquidity seed");
    if (id <= highest_id_ || find(id))
      throw std::runtime_error("native seed identifier");
    // A seed is a resting external participant. Reject crossing seeds before
    // writing an unreplayable instruction to the authoritative journal.
    for (const auto &seed : seeds_)
      if (seed.id && seed.instrument == instrument_id && seed.buy != buy &&
          (buy ? price >= seed.price : price <= seed.price))
        throw std::runtime_error("crossing native seed");
    if (seed_count_ == seeds_.size())
      throw std::runtime_error("native seed capacity");
    ExecutionOrder o{};
    o.id = id;
    o.instrument = instrument_id;
    o.buy = buy;
    o.quantity = quantity;
    o.price = price;
    auto e = make(seed_event);
    pack_order(e, o, 0);
    append(e);
    apply(e);
    barrier();
  }
  void cancel(std::uint64_t id, std::uint64_t now, std::uint64_t epoch) {
    request_cancel(id, now, epoch);
    barrier();
    auto e = make(route);
    put(e.payload, 0, id, 8);
    put(e.payload, 8, 1, 1);
    append(e);
    apply(e);
    drain_venue_reports();
    publish();
  }
  void request_cancel(std::uint64_t id, std::uint64_t now,
                      std::uint64_t epoch) {
    check_owner();
    if (epoch != epoch_)
      throw std::runtime_error("stale native epoch");
    const auto *o = find(id);
    if (!o || !o->leaves || o->unknown || o->cancel_pending || o->replacing)
      throw std::runtime_error("native order not cancellable");
    rate(now, true, false);
    auto e = make(cancel_intent);
    put(e.payload, 0, id, 8);
    put(e.payload, 32, now, 8);
    append(e);
    apply(e);
  }
  void replace(std::uint64_t id, std::uint32_t quantity, std::int64_t price,
               std::uint64_t now, std::uint64_t epoch) {
    check_owner();
    const auto *o = find(id);
    if (!o || !o->leaves || o->unknown || o->cancel_pending || o->replacing)
      throw std::runtime_error("native order not replaceable");
    auto candidate = *o;
    candidate.quantity = std::max(o->leaves, quantity);
    candidate.price = std::max(o->price, price);
    if (!quantity || price <= 0)
      throw std::runtime_error("native replace fields");
    risk(candidate, now, epoch, id, buy_cross(*o, price));
    rate(now, false, false);
    auto e = make(replace_intent);
    put(e.payload, 0, id, 8);
    put(e.payload, 8, price, 8);
    put(e.payload, 16, quantity, 4);
    put(e.payload, 32, now, 8);
    append(e);
    apply(e);
    // Explicitly pending. External replace semantics cannot be guessed; local
    // callers must deliver a replace ACK/reject. Admission reserves worst case.
  }
  void route_replace(std::uint64_t id, std::uint64_t epoch) {
    check_owner();
    authority(epoch);
    const auto *o = find(id);
    if (!o || !o->replacing || !o->routed || o->unknown)
      throw std::runtime_error("native replacement not routable");
    barrier();
    if (feed_enabled_)
      feed_.tick(monotonic_ns());
    authority(epoch);
    check_route_freshness(*o);
    auto e = make(route);
    put(e.payload, 0, id, 8);
    put(e.payload, 8, 2, 1);
    append(e);
    apply(e);
    drain_venue_reports();
    publish();
  }
  bool on_report(std::uint64_t id, NativeReport kind,
                 std::uint32_t quantity = 0, std::int64_t price = 0,
                 std::uint64_t execution = 0) {
    check_owner();
    if (staged_count_ == staged_.size())
      fail("native unpublished execution queue overload");
    if (kind == NativeReport::fill) {
      if (!execution)
        fail("native execution identity required");
      const auto *old = execution_slot(id, execution);
      if (old->execution) {
        if (old->quantity != quantity || old->price != price)
          fail("changed native duplicate execution");
        return false;
      }
      if (execution_count_ == static_cast<std::uint64_t>(limits_.executions))
        fail("native execution capacity");
    }
    const auto *order = find(id);
    if (!order)
      fail("unknown native execution order");
    auto next = *order;
    auto account = instrument(order->instrument).accounts[order->strategy];
    try {
      transition(next, account, kind, quantity, price);
    } catch (...) {
      failed_ = true;
      stop_.store(true);
      throw;
    }
    auto e = make(report_event);
    put(e.payload, 0, id, 8);
    put(e.payload, 8, execution, 8);
    put(e.payload, 16, quantity, 4);
    put(e.payload, 24, price, 8);
    put(e.payload, 32, static_cast<unsigned>(kind), 1);
    if (kind == NativeReport::fill && hook_)
      hook_("before_execution", last_ + 1);
    append(e);
    const auto began = monotonic_ns();
    apply(e);
    timing_.accounting_ns += monotonic_ns() - began;
    if (kind == NativeReport::fill && hook_)
      hook_("after_execution", last_);
    return true;
  }
  void invariants() const {
    for (const auto &o : orders_)
      if (o.id) {
        if (o.strategy >= 16 || o.filled > o.quantity ||
            o.leaves > o.quantity || (!o.replacing && o.reserved_quantity))
          throw std::runtime_error("native OMS invariant");
      }
    for (const auto &i : instruments_)
      if (i.id)
        for (const auto &a : i.accounts) {
          if (magnitude(a.position) > limits_.position ||
              checked_add(a.cash, checked_multiply(a.position, i.mark)) !=
                  checked_add(a.realized, a.unrealized(i.mark)))
            throw std::runtime_error("native account invariant");
        }
  }

private:
  static JournalEvent make(Event kind) {
    JournalEvent e{};
    e.kind = kind;
    e.size = 56;
    return e;
  }
  static void pack_order(JournalEvent &e, const ExecutionOrder &o,
                         std::uint64_t now) {
    put(e.payload, 0, o.id, 8);
    put(e.payload, 8, o.price, 8);
    put(e.payload, 16, o.quantity, 4);
    put(e.payload, 20, o.instrument, 2);
    put(e.payload, 22, o.strategy, 2);
    put(e.payload, 24, o.buy, 1);
    put(e.payload, 32, now, 8);
  }
  static ExecutionOrder unpack(const JournalEvent &e) {
    ExecutionOrder o{};
    o.id = get(e.payload, 0, 8);
    o.price = get(e.payload, 8, 8);
    o.quantity = o.leaves = get(e.payload, 16, 4);
    o.instrument = get(e.payload, 20, 2);
    o.strategy = get(e.payload, 22, 2);
    o.buy = get(e.payload, 24, 1);
    return o;
  }
  void check_owner() const {
    if (std::this_thread::get_id() != owner_ || closed_ || failed_)
      throw std::runtime_error("native owner/closed/failure gate");
  }
  [[noreturn]] void fail(const char *reason) {
    failed_ = true;
    stop_.store(true);
    throw std::runtime_error(reason);
  }
  void authority(std::uint64_t epoch) const {
    if (epoch != epoch_ || !armed() || !reconciled_ || !session_live_ ||
        (feed_enabled_ && !feed_.live()))
      throw std::runtime_error("native authority/feed gate");
  }
  void check_route_freshness(const ExecutionOrder &o) const {
    const auto elapsed = monotonic_ns() - o.intent_created_ns;
    const auto now = checked_add(o.intent_logical_now, elapsed);
    const auto &market = instrument(o.instrument);
    if (!market.live || now < 0 ||
        static_cast<std::uint64_t>(now) < market.time ||
        static_cast<std::uint64_t>(now) - market.time >
            static_cast<std::uint64_t>(limits_.stale_ns))
      throw std::runtime_error(
          "native market expired during intent durability");
  }
  void validate_itch(const replay::ItchEvent &e) const {
    const auto *symbol = book_->symbol(e.locate);
    if (e.type == 'R') {
      if (symbol && symbol->stock != e.stock)
        throw std::runtime_error("native locate reassignment");
    } else if (e.type == 'H' || e.book_event()) {
      if (!symbol)
        throw std::runtime_error("native input before directory");
      if ((e.type == 'H' || e.type == 'A' || e.type == 'F') &&
          symbol->stock != e.stock)
        throw std::runtime_error("native input stock/locate mismatch");
      const auto *order = book_->find(e.reference);
      if (e.type == 'A' || e.type == 'F') {
        if (order)
          throw std::runtime_error("duplicate native book reference");
      } else if (e.book_event()) {
        if (!order || order->locate != e.locate)
          throw std::runtime_error("native unknown/cross-symbol reference");
        if (e.type == 'U') {
          if (book_->find(e.replacement))
            throw std::runtime_error("duplicate native replacement reference");
        } else if (e.type != 'D' && e.quantity > order->quantity)
          throw std::runtime_error("native reduction exceeds leaves");
      }
    }
  }
  std::int64_t portfolio_pnl(std::uint16_t changed = 0,
                             std::int64_t mark = 0) const {
    std::int64_t pnl{};
    for (const auto &i : std::span(instruments_).first(instrument_count_))
      if (i.id)
        for (const auto &a : i.accounts)
          if (a.position || a.cash)
          pnl = checked_add(
              pnl, checked_add(a.cash, checked_multiply(
                                           a.position,
                                           i.id == changed ? mark : i.mark)));
    return pnl;
  }
  void append(const JournalEvent &e) {
    const auto began = monotonic_ns();
    try {
      if (hook_)
        hook_("before_append", last_ + 1);
      if (journal_) {
        const auto ticket = journal_->try_append(e);
        if (!ticket)
          fail("native journal queue/quota overload; admission halted");
        last_ = ticket;
      } else
        ++last_;
    } catch (...) {
      failed_ = true;
      stop_.store(true);
      throw;
    }
    timing_.enqueue_ns += monotonic_ns() - began;
  }
  const EngineInstrument *lookup_instrument(std::uint16_t id) const {
    for (const auto &i : std::span(instruments_).first(instrument_count_))
      if (i.id == id && id)
        return &i;
    return nullptr;
  }
  EngineInstrument &mutable_instrument(std::uint16_t id) {
    return const_cast<EngineInstrument &>(instrument(id));
  }
  ExecutionOrder *mutable_order(std::uint64_t id) {
    return const_cast<ExecutionOrder *>(find(id));
  }
  ExecutionOrder *free_order() {
    // Retain the newest terminal slots so a late ACK has a bounded history.
    ExecutionOrder *old{};
    for (auto &o : orders_) {
      if (!o.id)
        return &o;
      if (!o.active() && (!old || o.id < old->id))
        old = &o;
    }
    return old;
  }
  ExecutionIdentity *execution_slot(std::uint64_t id, std::uint64_t execution) {
    auto index =
        (id * 0x9e3779b97f4a7c15ULL ^ execution * 0xbf58476d1ce4e5b9ULL) &
        (executions_.size() - 1);
    for (std::size_t j = 0; j < executions_.size(); ++j) {
      auto &entry = executions_[(index + j) & (executions_.size() - 1)];
      if (!entry.execution || (entry.id == id && entry.execution == execution))
        return &entry;
    }
    fail("native execution index capacity");
  }
  void rate(std::uint64_t now, bool cancel, bool update) {
    const auto window = now / 1'000'000'000;
    if (window < rate_window_)
      throw std::runtime_error("native rate clock regression");
    const auto count =
        window == rate_window_ ? (cancel ? cancel_count_ : submit_count_) : 0;
    if (count >= static_cast<std::uint64_t>(cancel ? limits_.cancels
                                                   : limits_.submissions))
      throw std::runtime_error("native rate limit");
    if (update) {
      if (window > rate_window_) {
        rate_window_ = window;
        submit_count_ = cancel_count_ = 0;
      }
      ++(cancel ? cancel_count_ : submit_count_);
    }
  }
  static std::int64_t buy_cross(const ExecutionOrder &o, std::int64_t price) {
    return o.buy ? std::max(o.price, price) : std::min(o.price, price);
  }
  std::uint64_t client_id(std::uint64_t venue_id) const {
    for (const auto &o : orders_)
      if (o.id && (o.venue_id == venue_id || o.previous_venue_id == venue_id))
        return o.id;
    throw std::runtime_error("unknown local venue identity");
  }
  void risk(const ExecutionOrder &o, std::uint64_t now, std::uint64_t epoch,
            std::uint64_t exclude, std::int64_t cross = 0) const {
    authority(epoch);
    if (!o.instrument || o.strategy >= 16 || !o.quantity ||
        o.quantity > limits_.quantity || o.price <= 0 ||
        checked_multiply(o.price, o.quantity) > limits_.order_value)
      throw std::runtime_error("native order fields/value");
    const auto &m = instrument(o.instrument);
    if (!m.live || now < m.time ||
        now - m.time > static_cast<std::uint64_t>(limits_.stale_ns))
      throw std::runtime_error("native stale market");
    if (checked_multiply(magnitude(checked_add(o.price, -m.mark)), 10000) >
        checked_multiply(m.mark, limits_.collar_bps))
      throw std::runtime_error("native price collar");
    std::int64_t position{}, buy{}, sell{}, gross{}, net{}, own{}, pnl{},
        reserved{}, own_reserved{};
    std::size_t outstanding{};
    for (const auto &i : std::span(instruments_).first(instrument_count_))
      if (i.id) {
        for (unsigned s = 0; s < 16; ++s) {
          const auto &a = i.accounts[s];
          if (!a.position && !a.cash)
            continue;
          const auto value = checked_multiply(a.position, i.mark);
          gross = checked_add(gross, magnitude(value));
          net = checked_add(net, value);
          pnl = checked_add(pnl, checked_add(a.cash, value));
          if (s == o.strategy)
            own = checked_add(own, magnitude(value));
          if (i.id == o.instrument)
            position = checked_add(position, a.position);
        }
      }
    for (const auto &other : orders_)
      if (other.id != exclude && other.active()) {
        ++outstanding;
        const auto q = std::max(other.leaves, other.reserved_quantity);
        const auto price = other.replacing ? other.reserved_price : other.price;
        const auto value = checked_multiply(q, price);
        reserved = checked_add(reserved, value);
        if (other.strategy == o.strategy)
          own_reserved = checked_add(own_reserved, value);
        if (other.instrument == o.instrument) {
          if (other.buy)
            buy = checked_add(buy, q);
          else
            sell = checked_add(sell, q);
          const auto other_cross =
              other.replacing ? buy_cross(other, other.replacement_price)
                              : other.price;
          if (other.buy != o.buy &&
              (o.buy ? (cross ? cross : o.price) >= other_cross
                     : (cross ? cross : o.price) <= other_cross))
            throw std::runtime_error("native self trade prevention");
        }
      }
    const auto added = checked_multiply(o.quantity, o.price);
    if (outstanding >= static_cast<std::size_t>(limits_.outstanding) ||
        checked_add(checked_add(position, buy), o.buy ? o.quantity : 0) >
            limits_.position ||
        checked_add(checked_add(position, -sell),
                    o.buy ? 0 : -static_cast<std::int64_t>(o.quantity)) <
            -limits_.position ||
        checked_add(checked_add(gross, reserved), added) > limits_.gross ||
        checked_add(checked_add(magnitude(net), reserved), added) >
            limits_.net ||
        checked_add(checked_add(own, own_reserved), added) >
            limits_.strategy_gross ||
        pnl <= -limits_.daily_loss)
      throw std::runtime_error("native portfolio reservation/loss");
  }
  static void transition(ExecutionOrder &o, FinancialAccount &a,
                         NativeReport kind, std::uint32_t quantity,
                         std::int64_t price) {
    if (kind != NativeReport::fill && kind != NativeReport::cancel_reduce &&
        (quantity || price))
      throw std::runtime_error("native non-fill report fields");
    switch (kind) {
    case NativeReport::ack:
      o.acknowledged = true;
      o.unknown = false;
      break;
    case NativeReport::fill:
      if (!quantity || quantity > o.leaves || price <= 0 ||
          (o.buy ? price > o.price : price < o.price))
        throw std::runtime_error("native invalid fill");
      a.fill(o.buy, quantity, price);
      o.leaves -= quantity;
      o.filled += quantity;
      o.filled_value =
          checked_add(o.filled_value, checked_multiply(quantity, price));
      o.reserved_quantity =
          o.reserved_quantity > quantity ? o.reserved_quantity - quantity : 0;
      break;
    case NativeReport::replace_ack: {
      if (!o.replacing || o.filled - o.replace_filled > o.replacement_quantity)
        throw std::runtime_error("native ambiguous replace fill race");
      o.leaves = o.replacement_quantity - (o.filled - o.replace_filled);
      if (o.filled > UINT32_MAX - o.leaves)
        throw std::runtime_error("native replace quantity overflow");
      o.quantity = o.filled + o.leaves;
      o.price = o.replacement_price;
      o.replacing = false;
      o.reserved_quantity = 0;
      break;
    }
    case NativeReport::replace_reject:
      if (!o.replacing)
        throw std::runtime_error("native unsolicited replace reject");
      o.replacing = false;
      o.reserved_quantity = 0;
      break;
    case NativeReport::cancel_reject:
      if (!o.cancel_pending)
        throw std::runtime_error("native unsolicited cancel reject");
      o.cancel_pending = false;
      break;
    case NativeReport::cancel_reduce:
      if (o.replacing || !quantity || quantity > o.leaves || price)
        throw std::runtime_error("native ambiguous cancel decrement");
      o.leaves -= quantity;
      o.quantity -= quantity;
      if (!o.leaves)
        o.cancel_pending = false;
      break;
    case NativeReport::reject:
      if (o.acknowledged || o.filled)
        throw std::runtime_error("native reject after execution");
      [[fallthrough]];
    case NativeReport::cancel_ack:
    case NativeReport::expire:
      if (o.replacing)
        throw std::runtime_error("native ambiguous cancel/replace");
      o.leaves = 0;
      o.cancel_pending = false;
      o.unknown = false;
      break;
    default:
      throw std::runtime_error("native report kind");
    }
  }
  void drain_venue_reports() {
    while (pending_count_) {
      const auto report = pending_[pending_head_];
      if (!(report.id & 1)) {
        ++venue_report_sequence_;
        ++pending_head_;
        --pending_count_;
        continue;
      } // separately seeded external local liquidity
      const auto id = client_id(report.id);
      NativeReport kind = NativeReport::ack;
      switch (report.kind) {
      case sim::VenueReportKind::acknowledged:
        kind = NativeReport::ack;
        break;
      case sim::VenueReportKind::fill:
        kind = NativeReport::fill;
        break;
      case sim::VenueReportKind::canceled:
        kind = NativeReport::cancel_ack;
        break;
      case sim::VenueReportKind::rejected:
        kind = find(id) && find(id)->cancel_pending
                   ? NativeReport::cancel_reject
               : find(id) && find(id)->replacing ? NativeReport::replace_reject
                                                 : NativeReport::reject;
        break;
      case sim::VenueReportKind::replaced:
        kind = NativeReport::replace_ack;
        break;
      default:
        fail("unsupported native venue report");
      }
      on_report(id, kind, kind == NativeReport::fill ? report.quantity : 0,
                kind == NativeReport::fill ? report.price : 0,
                kind == NativeReport::fill ? venue_report_sequence_ + 1 : 0);
    }
  }
  void apply(const JournalEvent &e) {
    const auto p = std::span<const std::byte>(e.payload);
    if (e.kind != itch_event && e.kind != feed_record && e.size != 56)
      throw std::runtime_error("native event size/version");
    switch (e.kind) {
    case config: {
      const auto values = limits_.values();
      const auto part = get(p, 0, 8);
      if (part > 2 || (config_parts_ & (1U << part)))
        throw std::runtime_error("native config sequence");
      for (unsigned j = 0; j < 5 && part * 5 + j < values.size(); ++j)
        if (get(p, 8 + j * 8, 8) !=
            static_cast<std::uint64_t>(values[part * 5 + j]))
          throw std::runtime_error("native persisted limits mismatch");
      if (part == 2 && get(p, 32, 8) != static_cast<unsigned>(options_.profile))
        throw std::runtime_error("native persisted durability mismatch");
      config_parts_ |= 1U << part;
      break;
    }
    case restart:
      if (get(p, 0, 8) != epoch_ + 1)
        throw std::runtime_error("native epoch sequence");
      epoch_ = get(p, 0, 8);
      armed_ = reconciled_ = session_live_ = false;
      stop_.store(true);
      for (auto &o : orders_)
        if (o.active())
          o.unknown = true;
      for (auto &i : instruments_)
        i.live = false;
      feed_.restart();
      break;
    case control:
      if (get(p, 0, 1) == 1) {
        armed_ = true;
        stop_.store(false);
      } else if (get(p, 0, 1) == 2) {
        armed_ = false;
        stop_.store(true);
        for (auto &o : orders_)
          if (o.active())
            o.cancel_pending = true;
      } else if (get(p, 0, 1) == 3) {
        reconciled_ = true;
        for (auto &o : orders_)
          o.unknown = false;
      } else if (get(p, 0, 1) == 4) {
        session_live_ = true;
      } else if (get(p, 0, 1) == 5) {
        session_live_ = false;
      } else
        throw std::runtime_error("native control event");
      break;
    case market_event: {
      const auto id = static_cast<std::uint16_t>(get(p, 0, 2));
      auto *i = const_cast<EngineInstrument *>(lookup_instrument(id));
      if (!i) {
        if (!id || instrument_count_ == 64)
          throw std::runtime_error("native replay instrument bound");
        i = &instruments_[instrument_count_++];
        i->id = id;
      }
      i->mark = get(p, 8, 8);
      i->time = get(p, 16, 8);
      i->live = get(p, 24, 1);
      if (portfolio_pnl() <= -limits_.daily_loss) {
        armed_ = false;
        stop_.store(true);
      }
      break;
    }
    case itch_event:
    case feed_record: {
      replay::ItchEvent decoded;
      if (!replay::decode_itch(p.first(e.size), decoded))
        throw std::runtime_error("native replay ITCH");
      book_->apply(decoded);
      if (decoded.type == 'S') {
        session_ = decoded.state;
        session_live_ = session_ == 'Q';
      }
      if (e.kind == feed_record) {
        feed_enabled_ = true;
        feed_.replay_record(p.first(e.size));
      }
      break;
    }
    case intent: {
      const auto o = unpack(e);
      auto *slot = free_order();
      if (!slot || o.id <= highest_id_ || o.strategy >= 16)
        throw std::runtime_error("native replay intent");
      *slot = o;
      slot->intent_ticket = last_;
      slot->intent_logical_now = get(p, 32, 8);
      slot->intent_created_ns = monotonic_ns();
      highest_id_ = o.id;
      rate(get(p, 32, 8), false, true);
      break;
    }
    case cancel_intent: {
      auto *o = mutable_order(get(p, 0, 8));
      if (!o)
        throw std::runtime_error("native replay cancel");
      o->cancel_pending = true;
      rate(get(p, 32, 8), true, true);
      break;
    }
    case replace_intent: {
      auto *o = mutable_order(get(p, 0, 8));
      if (!o)
        throw std::runtime_error("native replay replace");
      o->replacing = true;
      o->intent_ticket = last_;
      o->intent_logical_now = get(p, 32, 8);
      o->intent_created_ns = monotonic_ns();
      o->replacement_price = get(p, 8, 8);
      o->replacement_quantity = get(p, 16, 4);
      o->replace_filled = o->filled;
      o->reserved_price = std::max(o->price, o->replacement_price);
      o->reserved_quantity = std::max(o->leaves, o->replacement_quantity);
      rate(get(p, 32, 8), false, true);
      break;
    }
    case seed_event: {
      const auto o = unpack(e);
      if (!venue_.submit({++venue_identity_ * 2, o.instrument,
                          o.buy ? Side::buy : Side::sell, sim::VenueKind::limit,
                          o.price, o.quantity}))
        throw std::runtime_error("native seed venue busy");
      sim::VenueReport r;
      if (!venue_.pop(r) || r.kind != sim::VenueReportKind::acknowledged ||
          venue_.pop(r))
        throw std::runtime_error("native seed crossed/rejected");
      highest_id_ = std::max(highest_id_, o.id);
      if (seed_count_ == seeds_.size())
        throw std::runtime_error("native replay seed capacity");
      seeds_[seed_count_++] = o;
      ++venue_report_sequence_;
      break;
    }
    case route: {
      auto *o = mutable_order(get(p, 0, 8));
      if (!o)
        throw std::runtime_error("native replay route");
      // Reports not persisted before a crash stay pending until reconcile().
      // Normal append ordering drains one route fully before the next route.
      while (pending_count_ && !(pending_[pending_head_].id & 1)) {
        ++pending_head_;
        --pending_count_;
        ++venue_report_sequence_;
      }
      if (pending_count_)
        throw std::runtime_error("native unconsumed venue reports");
      const auto began = monotonic_ns();
      bool result;
      if (get(p, 8, 1) == 1)
        result = venue_.cancel(o->venue_id);
      else if (get(p, 8, 1) == 2) {
        o->previous_venue_id = o->venue_id;
        o->venue_id = ++venue_identity_ * 2 + 1;
        result = venue_.replace(o->previous_venue_id,
                                {o->venue_id, o->instrument,
                                 o->buy ? Side::buy : Side::sell,
                                 sim::VenueKind::limit, o->replacement_price,
                                 o->replacement_quantity});
      } else {
        o->routed = true;
        o->venue_id = ++venue_identity_ * 2 + 1;
        result = venue_.submit({o->venue_id, o->instrument,
                                o->buy ? Side::buy : Side::sell,
                                sim::VenueKind::limit, o->price, o->quantity});
      }
      if (!result)
        throw std::runtime_error("native venue report backpressure");
      pending_head_ = pending_count_ = 0;
      sim::VenueReport r;
      while (venue_.pop(r))
        pending_[pending_count_++] = r;
      timing_.matching_ns += monotonic_ns() - began;
      break;
    }
    case report_event: {
      const auto id = get(p, 0, 8), execution = get(p, 8, 8);
      const auto quantity = static_cast<std::uint32_t>(get(p, 16, 4));
      const auto price = static_cast<std::int64_t>(get(p, 24, 8));
      const auto kind = static_cast<NativeReport>(get(p, 32, 1));
      // Consume the corresponding deterministic venue response during replay.
      // Direct lifecycle tests also use reports without a simulated route.
      while (pending_count_) {
        const auto vr = pending_[pending_head_++];
        --pending_count_;
        ++venue_report_sequence_;
        if (vr.id & 1) {
          const auto expected = vr.kind == sim::VenueReportKind::fill
                                    ? NativeReport::fill
                                : vr.kind == sim::VenueReportKind::acknowledged
                                    ? NativeReport::ack
                                : vr.kind == sim::VenueReportKind::replaced
                                    ? NativeReport::replace_ack
                                : vr.kind == sim::VenueReportKind::canceled
                                    ? NativeReport::cancel_ack
                                    : (find(id) && find(id)->cancel_pending
                                           ? NativeReport::cancel_reject
                                       : find(id) && find(id)->replacing
                                           ? NativeReport::replace_reject
                                           : NativeReport::reject);
          if (client_id(vr.id) != id || kind != expected ||
              (kind == NativeReport::fill &&
               (vr.quantity != quantity || vr.price != price ||
                venue_report_sequence_ != execution)))
            throw std::runtime_error("native replay venue report mismatch");
          break;
        }
      }
      auto *o = mutable_order(id);
      if (!o)
        throw std::runtime_error("native replay unknown report");
      auto &a = mutable_instrument(o->instrument).accounts[o->strategy];
      if (kind == NativeReport::fill) {
        auto *entry = execution_slot(id, execution);
        if (entry->execution)
          throw std::runtime_error("duplicate native journal execution");
        transition(*o, a, kind, quantity, price);
        *entry = {id, execution, price, quantity};
        ++execution_count_;
      } else {
        transition(*o, a, kind, quantity, price);
        if (kind == NativeReport::replace_reject && o->previous_venue_id)
          o->venue_id = o->previous_venue_id;
      }
      const auto pnl = portfolio_pnl();
      if (pnl <= -limits_.daily_loss) {
        armed_ = false;
        stop_.store(true);
      }
      if (!replaying_) {
        if (staged_count_ == staged_.size())
          throw std::runtime_error("native replay response bound");
        staged_[staged_count_++] = {id,       execution, last_, price,
                                    quantity, kind,      false};
      }
      break;
    }
    default:
      throw std::runtime_error("unknown native journal event version");
    }
  }
  ExecutionLimits limits_;
  JournalOptions options_;
  std::thread::id owner_;
  Hook hook_;
  std::unique_ptr<replay::HistoricalBook> book_;
  ImbalanceStrategy strategy_;
  NativeFeed feed_;
  std::array<ExecutionOrder, 256> seeds_{};
  sim::PriceTimeExchange<256> venue_;
  std::array<sim::VenueReport, 516> pending_{};
  std::array<EngineInstrument, 64> instruments_{};
  std::array<ExecutionOrder, 256> orders_{};
  std::vector<ExecutionIdentity> executions_;
  std::array<PublishedExecution, 1024> staged_{}, published_{};
  std::unique_ptr<BinaryJournal> journal_;
  ExecutionTiming timing_{};
  std::atomic<bool> stop_{true};
  std::uint64_t last_{}, epoch_{}, highest_id_{}, execution_count_{},
      venue_report_sequence_{}, rate_window_{}, submit_count_{},
      cancel_count_{}, publications_{}, venue_identity_{};
  std::size_t instrument_count_{}, pending_head_{}, pending_count_{},
      staged_count_{}, published_head_{}, published_count_{}, seed_count_{};
  unsigned config_parts_{};
  char session_{};
  bool armed_{}, reconciled_{}, session_live_{}, failed_{}, closed_{},
      replaying_{true}, feed_enabled_{};
};
} // namespace pulsebook::production
