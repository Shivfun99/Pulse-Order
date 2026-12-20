# System design

The runtime boundary matters: `pulsebook_production_native --pipeline` is the integrated financial owner; `pulsebook_historical_benchmark` is the all-market reconstruction/strategy benchmark; `pulsebook_afxdp_probe` is a packet-level ITCH strategy engine; DPDK applications use the original fixed L2 engine. Their measurements cannot be substituted for one another.

## Implemented system

```mermaid
flowchart TB
  subgraph Historical[Historical benchmark executable]
    FILE[BinaryFile recording] --> FRAME[Two-byte length reader]
    FRAME --> DEC[Validated ITCH event]
    DEC --> HB[Full-depth displayed MBO book]
    HB --> VIEW[Five-level view and strategy]
    HB --> REF[Independent reference comparison]
  end
  subgraph Native[Integrated native financial executable]
    PROD[Paced synthetic feed producer] --> IQ[8192-slot SPSC queue]
    IQ --> FEED[A/B session and sequence arbitration]
    FEED --> NB[ITCH and historical book]
    NB --> STRAT[Five-level imbalance strategy]
    STRAT --> RISK[Risk reservation]
    RISK --> OMS[OMS intent]
    OMS --> ENC[48-byte internal order]
    ENC --> VENUE[Local price-time exchange]
    VENUE --> EXE[Execution identity and leaves checks]
    EXE --> ACCT[Integer financial accounts]
    ACCT --> STAGE[Bounded staged responses]
    STAGE --> PUB[Publication and consumer assertions]
    FEED --> WAL[1024-record WAL queue]
    OMS --> WAL
    ACCT --> WAL
    WAL --> WR[Sequential writer and fdatasync]
    WR -. Intent durable barrier .-> VENUE
    WR -. Strict or group execution barrier .-> PUB
    WR --> SNAP[Background durable-prefix snapshot]
    WR --> FOL[Checked local follower mirror]
  end
  CTRL[Python launch, identities and resource sampling] -. Orchestrate .-> PROD
  CTRL -. Independent reference checks .-> PUB
  NET[Separate AF_XDP and DPDK applications] --> PKT[Packet strategy and order response]
  SERVICE[Python reference service controls and metrics] --> PY[Preserved Python financial reference]
```

Solid arrows represent processing or storage input; dotted arrows are supervision or synchronization. Historical input is not currently wired through the complete native financial owner. Native benchmarks synthesize ITCH/A/B packet events and actual native simulated fills. The network applications have distinct pipelines described in [NETWORKING](NETWORKING.md) and [DPDK](DPDK.md).

## Ownership and synchronization

```mermaid
flowchart LR
  PT[Producer thread] -->|scheduled arrivals| IN[8192 bounded SPSC slots]
  IN --> OT[One execution owner thread]
  OT -->|records under short mutex| JQ[1024 bounded WAL slots]
  JQ --> WT[Journal writer thread]
  WT -->|durable watermark and condition notification| OT
  OT --> RESP[Owner-controlled staged and published response queues]
  OT -. request durable-prefix capture .-> SW[Optional snapshot worker]
  WT --> LOG[Authoritative WAL]
  LOG --> SW
  LOG --> ST[Optional standby polling thread]
  SW --> SS[Checksummed snapshot files]
  ST --> MIR[Checked diagnostic mirror]
  PY[Python parent] -. launch and sample procfs .-> OT
```

The producer and consumer queue use release publication and acquire observation; head/tail atomics are aligned to separate 64-byte cache lines. One producer and one consumer is the contract. This is an atomic SPSC design, not proof that every target's atomic implementation or the whole application is lock-free. Journal admission uses a bounded queue with mutex/condition-variable synchronization. The owner alone mutates book, risk, OMS, venue and accounts. Snapshot I/O happens outside the journal capture mutex; the captured descriptor pins the WAL inode/fence. A follower reads checked records and cannot mutate primary financial state.

The Python orchestrator samples resources, freezes the executable and records source hashes; it is not a per-order RPC service. Native benchmark statistics are collected by the executable. The owner-authenticated Unix control server and Prometheus-style metrics belong to the preserved Python reference service; they are not an independently deployed native control plane.

## Engineering decisions

| Decision | Actual implementation and trade-off |
|---|---|
| Language/build | C++20 header library, separate executable entry points, CMake ≥3.22; GCC/Clang warnings treated as errors. Tests retain assertions with `-UNDEBUG`. |
| Prices/accounts | Integer prices and checked financial arithmetic avoid binary floating-point money drift. Independent Python/Fraction tests check accounting. |
| Historical book | Lazy locate-indexed symbols, reference hash map, price trees and intrusive reference FIFO links. Dynamic allocation remains; no universal zero-allocation claim. |
| Financial layout | Bounded 64 instruments, 16 strategy indices, 256 OMS entries and preallocated execution-identity retention. Capacity exhaustion gates work. |
| Single owner | Financial transitions are serialized without per-order Python/SQLite/RPC. A stalled durable barrier also stalls that owner; queue-inclusive measurements expose this. |
| Reservations | Buys/sells and pending replacements retain worst-case liability until lifecycle state permits release. Early fills and late ACKs are validated. |
| WAL | Versioned fixed 96-byte records with big-endian fields, bounded payload, sequence and CRC32; corruption is detected, not silently repaired. |
| Snapshots | Validated durable log prefixes simplify consistent book/feed/financial recovery but grow with WAL length; compaction is absent. |
| Local authority | Original-WAL `flock`, leadership epoch, reconciliation and explicit rearm. A mirror is not consensus or a durable quorum. |
| Networking | Generic/copy AF_XDP permits selective real-NIC packet experiments without detaching the driver. DPDK virtual rings verify a different packet path without physical NIC ownership. |
| Python | Independent reference models, fault/recovery harnesses, reporting and process supervision remain valuable independent implementations. |

See [native execution and four durability modes](../NATIVE_EXECUTION.md), [book internals](ORDER_BOOK.md), [benchmark methodology](../PERFORMANCE_METHODOLOGY.md) and [limits/readiness](../PRODUCTION_READINESS_AUDIT.md).

Source anchors: [execution owner](../../include/pulsebook/production/execution_engine.hpp), [WAL](../../include/pulsebook/production/binary_journal.hpp), [native CLI](../../apps/production_execution.hpp), [input queue](../../include/pulsebook/bench/spsc_queue.hpp), [orchestrator](../../scripts/production/native_pipeline.py).
