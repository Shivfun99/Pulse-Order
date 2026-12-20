# Architecture

The current [native execution owner](NATIVE_EXECUTION.md) connects feed, financial
state, simulator, WAL, snapshots and local follower in C++. Its measurements and
completion gates are in the [improvement report](IMPROVEMENT_REPORT.md).

The architecture below describes the retained Python/SQLite reference and earlier
packet paths. Keep their latency and readiness evidence separate from the native owner.

The durable path now reads each native RPC response in bounded chunks, with a
single total response deadline and a permanent transport fault on malformed,
oversized, unsolicited or timed-out responses. Requests remain serialized.
One `market_batch` transaction commits the session and every visible market
update from one feed packet before strategy admission; validation failure rolls
back the entire batch. Client order and venue durability remain FULL.

Three [candidate native components](NATIVE_DURABILITY.md) are separate from this
path: an append-only binary journal with one producer/one writer, a checked
financial accounting kernel, and a background durable-prefix snapshot copier.
They have not replaced Python OMS/risk, Soup/OUCH transport or coordinated
financial/book recovery. The native journal uses a mutex and bounded array;
state ownership is explicit and no custom lock-free allocator is introduced.

```mermaid
flowchart LR
    ITCH[Historical or MoldUDP64 ITCH] --> AB[Bounded A/B arbitration and sequence gate]
    AB --> Native[Native C++ ITCH decoder / full-depth book / independent reference / strategy]
    Native --> Gate[Local Python portfolio admission and kill barrier]
    Gate --> WAL[SQLite WAL event, state and intention transaction]
    WAL --> OUCH[Local OUCH 4.2 / SoupBinTCP 3.00 gateway]
    OUCH --> Venue[Native C++ price-time simulator]
    Venue --> Reports[Sequenced reports and execution identity ledger]
    Reports --> WAL
    WAL --> Snap[Independent WAL-reader snapshot worker]
    WAL --> Ops[Owner-only Unix HTTP controls and metrics]
```

`apps/pulsebook_production_native.cpp` reuses `HistoricalBook`, `ReferenceBook`,
`ImbalanceStrategy` and `PriceTimeExchange`; it does not implement a second C++
matching algorithm. Bounded local pipes connect it to `scripts/production/`.
`TradingSession`, `Gateway` and `Engine` exercise market-data reconstruction,
strategy, atomic portfolio admission, durable intention, protocol encoding,
native matching and execution accounting end to end.

The original `TradingPipeline` and full historical benchmarks remain a fast,
single-threaded C++ engineering workload with synthetic feedback. They do not
implicitly acquire journaling, portfolio concurrency or operational controls.
The new Python layer favors explicit safety and recoverability over latency;
its measured processing includes interpreter, copying/serialization and SQLite
commit costs and must never inherit the original nanosecond claims.

The local venue journals seeds, requests and exact generated responses before
returning them. Restart reconstructs the native venue by deterministic replay and
checks every response, then resumes the client's persisted Soup cursor. A lost
ACK/fill is replayed without resubmitting its order. Replay history is bounded at
32,768 reports; admission reserves cancellation headroom before mutation.

Native market-book snapshots preserve symbols, active orders and FIFO priority,
with sequence/session metadata, version, exact lengths and CRC32. A coordinated
bundle joins that book with client and venue snapshots. SHA-256 associations
prevent accidentally mixing snapshots. Restore creates a new directory atomically
and stays gated until fresh data, reconciliation and owner rearm. Checksums assume
a trusted owner. A local standby verifies a bounded event replica; promotion
reopens the original authoritative directory under its OS lock and stays gated.

Live routing and multi-host quorum are absent. The Python layer defaults to
64 instruments; the separate native historical path tested all 8,906 symbols.
See [readiness and evidence](PRODUCTION_READINESS_REPORT.md).

Routing holds the client's journal lock through native execution and venue
commit. Closing an engine sets the admission barrier immediately, then waits
for that route before releasing its process fence. Closed engine objects lose
routing authority. Native subprocess exit failures propagate to the caller,
including sanitizer errors at shutdown.
