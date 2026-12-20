# Native execution, durability and recovery

`pulsebook_production_native --pipeline` connects the native journal, accounting,
book, strategy, portfolio risk, OMS and simulated venue. Python launches processes,
records resources and compares independent results; it does not process individual
orders in this mode. The earlier Python/SQLite path remains a reference. Existing
deployment examples still describe that reference service, not an installed native
trading service. Neither path connects to a live exchange.

The integrated leg of the existing quick/standard/full validation profiles now
uses the native owner too. `--python-reference` explicitly selects the preserved
Python per-order implementation. Python control microbenchmarks and correctness
tests remain reference measurements, with their scope kept separate.

The native internal order envelope is 48 bytes, with day-order time-in-force value
2 and the existing IOC value 1. It is not OUCH. The reference's OUCH/Soup subset
has not become a certified native exchange gateway.

## Thread ownership and data flow

```mermaid
flowchart LR
  P[Producer] --> Q[8192-slot SPSC input queue]
  Q --> F[Native MoldUDP64 A/B arbitration]
  F --> B[ITCH decode and historical book]
  B --> S[Five-level view and imbalance strategy]
  S --> R[Portfolio risk and native OMS]
  R --> E[Encode 48-byte order]
  R --> J[1024-record journal queue]
  J --> W[Writer: write and fdatasync]
  W --> I[Intent durability barrier]
  E --> I
  I --> V[Price-time exchange simulator]
  V --> A[Execution identity, OMS and accounting]
  A --> J
  A --> T[Bounded unpublished responses]
  W --> C[Commit watermark]
  T --> C
  C --> O[Bounded published responses]
  O --> K[Consumer validates ACKs and fills]
  W --> N[Background durable-prefix snapshots]
  W --> M[Read-only shared-storage follower]
```

One owner mutates the book, portfolio, OMS and venue. Separate threads own input
production and journal writing; optional snapshot and follower workers operate
on the journal. There is no per-order subprocess, JSON conversion, pipe RPC or
SQLite transaction. The writer reuses the tested bounded ring and short mutex.

Mold framing is validated before delivery: fixed session identity, complete
lengths, at most 64 records per packet and 56 bytes per ITCH record. The arbiter
holds up to 1,024 reordered records, compares recent duplicate bytes, delivers only
contiguous sequences and gates trading on gaps, missing/stale channels and end
markers. Sequenced ITCH records advance the persisted book/feed cursor together.
Restart clears transient pending packets, retains recent identities through replay
and requires fresh A/B traffic.

For paced tests, producer enqueue time is market arrival time. Queueing cannot
refresh an old quote. Rate zero is a saturation calibration: queued work requests
generate synthetic feed events when serviced. Its burst queue latencies must not
be presented as physical network latency or sustainable offered-rate latency.

## Financial guarantees and bounds

The owner holds 256 OMS records, 64 instrument entries and 16 strategy indices.
It reserves buys and sells independently and checks quantity/value, worst-case
position, gross/net and strategy exposure, outstanding/rate limits, collar,
daily loss, market/session freshness, epoch and kill state. Replacement reserves
the worst old/new quantity and price. Venue replacements lose time priority;
cancel and replacement intentions are persisted before local routing.

`FinancialAccount` supplies checked integer position, cash, signed cost and PnL.
The OMS validates execution identity and leaves first. A preallocated open-address
table retains identities after terminal slots recycle; changed duplicate fills
halt the owner. Tests cover early fills, late ACKs, partial closes, long/short
crossing, replacement liability, cancellation races and independent reference
comparisons.

Authority and freshness are checked again after waiting for intent durability.
A storage stall can stop a hedge with its intention still reserved. Failure must
retain the extra executed leg, rather than reporting a flat account. Because the
local simulator shares the committed route log, reconciliation can prove an
unrouted intention absent and reject it. It never blindly resends it. An external
exchange would require its own authoritative reconciliation protocol.

Financial tables and queues allocate at startup. The historical book still
allocates nodes for new displayed orders, and the validation reference allocates
its own state. Zero allocations for the complete book pipeline are not established.
The 8,906-symbol historical reference replay is separate from this bounded
64-instrument financial owner; it is not an all-market durable OMS result.

## Durability contracts

The WAL uses 96-byte big-endian records with version, sequence, bounded 56-byte
payload, canonical padding and CRC32. CRC detects accidental corruption. Files
must be private, owned, regular and singly linked; final symlinks are refused.
An exclusive WAL `flock` fences native writers. Recovery rejects bad sequences,
versions, lengths, CRCs and torn tails without silent truncation.

| Mode | Before routing | Before publishing execution responses |
|---|---|---|
| Memory | No durable storage | No durability claim |
| Strict | Wait for intent watermark | Wait for required execution records to sync |
| Group | Same intent guarantee | Same guarantee with bounded collection/batching |
| Async | Intent still waits for durability | Execution publication may precede sync |

Standalone strict trials retain one record per sync. Integrated strict execution
collects transaction records until the owner requests a durable prefix; it then
writes/syncs without an extra collection delay. Group mode flushes at the configured
batch threshold or the oldest record's absolute deadline. An explicit barrier can
flush earlier. `--batch` bounds the owner group; `--journal-batch` bounds the writer
batch and `--group-window-us` sets its maximum collection window. Neither mode
acknowledges required durability at enqueue.

Async targets a sync every 10 ms and flushes on successful close. This is not a
maximum loss window: executions acknowledged after the last successful sync can
be lost. A request for durable intent wakes the writer immediately rather than
waiting for that timer. A successful close does not make earlier async acknowledgements synchronous.
All modes depend on the OS/filesystem/device sync contract. SIGKILL is a local
process-crash test, not power-loss certification.

The default journal ceiling is one million records, with an implementation maximum
of ten million. The orchestrator records explicit loss/resource budgets for long
benchmarks. There is no journal rotation or compaction. The integrated WAL reserves
space in 4 MiB extents, capped by its record quota, using Linux `FALLOC_FL_KEEP_SIZE`.
Logical EOF and replay framing stay unchanged; failed allocation gates admission.
Extent growth is included in writer timing. `--no-preallocate` permits an explicit
comparison. Direct/asynchronous I/O and moving state to internal NVMe remain
unevaluated. Measured workspace storage is the USB ZEB-SD13/ext4 volume.

## Snapshots, replication and failover

The WAL contains inputs for book/feed cursor, OMS, accounts, identities and the
local venue. Its durable prefix is therefore a coordinated recovery source.
It is an event-prefix snapshot, rather than compact materialized state; replay
time grows with journal length.

Capture duplicates the journal descriptor and durable watermark under its mutex.
Copy, validation, sync and unique-name publication run outside that mutex. The
descriptor pins the inode and fence until copying finishes. Restore validates
the header, exact length and every record before publishing a fresh WAL; it never
overwrites an existing target. The soak harness retains two periodic prefixes
plus a final snapshot. Orphan temporary files after SIGKILL remain for inspection.

`NativeStandby` mirrors at most 64 checked complete records per poll. It verifies
source identities, regression and a mirrored boundary and syncs its bounded copy.
Observed source records may precede source sync: this mirror is diagnostic, not
a durability quorum. Promotion requires catching up, suspecting failure and
acquiring the **original** WAL fence. Reopen validates/syncs that authority,
advances its epoch and remains gated until reconciliation, fresh markets and
explicit rearm. A quiet live primary still blocks promotion. There is no
multi-host consensus or independent-disk promotion authority.

## Reproduce

```bash
# Build, all tests, independent references and four native execution modes.
./scripts/production_validate.sh --profile native-execution --cpu 4 --producer-cpu 5

# Latency-only run; retain the earlier Python baseline separately.
./scripts/production_validate.sh --profile durable-performance --cpu 4 --producer-cpu 5
./scripts/production_validate.sh --profile durable-performance --python-reference --cpu 4

# Final sprint: tests/sanitizers, bounded tuning, repeated paced confirmations,
# 150% tests, exactly one 900-second soak and evidence report.
python3 -B scripts/production/optimization_sprint.py \
  --output results/local/optimization_reproduction \
  --build-dir build-production --cpu 4 --peer-cpu 5

# Restore into a NEW directory, matching the source's mode and configuration.
./build-production/pulsebook_production_native --pipeline --mode strict \
  --recover --reconcile --restore PATH/TO/execution.snapshot --output NEW_DIRECTORY
```

Choose allowed CPUs on different physical cores. No sudo, NIC binding or real
exchange access is needed. Results contain quantiles with sample coverage, bounded
raw distributions, queue windows, identities, process resources and financial
state. `--trace` adds writer/tick timestamps for `analyze_native_trace.py`.
Publication requires at least 1,000 samples for p99, 10,000 for p99.9 and 100,000
for p99.99. An unfinished run cannot establish a soak result.


<!-- release-sequences -->
## Mode-specific ordering

These sequences show the required barrier contract, not one disk sync per every arrow. A completed hedged tick routes two orders; the owner may batch group work. Strict/group never call enqueue completion durable. See [measured storage and load methodology](PERFORMANCE_METHODOLOGY.md).

### Memory

```mermaid
sequenceDiagram
  participant O as Native owner
  participant V as Local venue
  participant C as Fill consumer
  O->>O: Decode feed, book, strategy, reserve risk and OMS intent
  O->>O: Encode internal order
  O->>V: Route without storage barrier
  V-->>O: ACK and execution
  O->>O: Check identity, leaves and account arithmetic
  O->>C: Publish response without durability guarantee
```

Memory mode cannot restore those transitions from a nonexistent WAL. Risk/accounting invariants still apply in the running process.

### Strict

```mermaid
sequenceDiagram
  participant O as Native owner
  participant J as Bounded journal queue
  participant W as Writer
  participant V as Local venue
  participant C as Fill consumer
  O->>J: Feed, market and reserved OMS intent records
  O->>W: Request durable intent prefix
  J->>W: Collect ready transaction records
  W->>W: Sequential write and fdatasync
  W-->>O: Intent watermark reached
  O->>O: Recheck epoch, kill and market freshness
  O->>V: Route encoded order
  V-->>O: ACK and execution
  O->>O: Deduplicate and apply accounting
  O->>J: Venue, execution and accounting records
  O->>W: Request publication prefix
  J->>W: Sequential records
  W->>W: Write and fdatasync
  W-->>O: Publication watermark reached
  O->>C: Publish committed execution response
```

### Group commit

```mermaid
sequenceDiagram
  participant O as Native owner
  participant J as Bounded journal queue
  participant W as Writer
  participant V as Local venue
  participant C as Fill consumer
  O->>J: Reserve and enqueue intents up to owner batch
  J->>W: Gather up to writer batch or oldest deadline
  O->>W: Explicit required prefix can flush early
  W->>W: Write batch and fdatasync
  W-->>O: Committed intent watermark
  O->>O: Recheck authority and freshness per route
  O->>V: Route committed intents
  V-->>O: Executions
  O->>O: Apply validated financial transitions
  O->>J: Execution records
  J->>W: Bounded batch collection
  O->>W: Wait for required publication prefix
  W->>W: Write and fdatasync
  W-->>O: Committed execution watermark
  O->>C: Publish durable responses
```

Owner batch and writer record batch are independent. Collection can amortize syncs but make early ticks wait. Supported paced group runs may have smaller realized groups than a saturation batch.

### Async execution persistence

```mermaid
sequenceDiagram
  participant O as Native owner
  participant W as Journal writer
  participant V as Local venue
  participant C as Fill consumer
  O->>W: Enqueue intent and request durable prefix
  W->>W: Write and fdatasync immediately on request
  W-->>O: Intent committed
  O->>O: Recheck authority and freshness
  O->>V: Route order
  V-->>O: Execution
  O->>O: Deduplicate and account
  O->>W: Enqueue execution records
  O->>C: Publish before execution sync is required
  W->>W: Periodic sync or another explicit durable request
```

The async publication-to-successful-sync interval is a potential loss window. The 10 ms timer is a target, not a hard upper bound. A successful close flushes outstanding work but cannot retroactively strengthen previous acknowledgements.

## Local recovery and takeover

```mermaid
flowchart TB
  PRIMARY[Primary holding original WAL flock] --> WAL[Original authoritative WAL]
  WAL --> COPY[Standby validates and mirrors records]
  COPY --> SUSPECT[Failure suspicion or explicit local test]
  SUSPECT --> LOCK{Acquire original WAL fence?}
  LOCK -->|No| DENY[Reject promotion while primary owns fence]
  LOCK -->|Yes| REPLAY[Validate log, restore prefix and replay]
  SNAP[Checksummed durable-prefix snapshot] --> REPLAY
  REPLAY --> EPOCH[Advance leadership epoch and stay disarmed]
  EPOCH --> REC[Reconcile OMS, accounts and local venue]
  REC --> FEED[Require fresh contiguous A/B session traffic]
  FEED --> ARM[Explicit rearm after gates pass]
```

The mirror is diagnostic and can observe written-but-unsynced source records. It does not authorize independent-disk or multi-host promotion. The original WAL fence, epoch and local venue reconciliation remain authoritative. No network quorum or partition-tolerant consensus is implemented.

Final-soak snapshot recovery in a **new directory** reproduced 7,202 executions, account values, book state and feed cursor exactly, advanced to epoch 2 and remained disarmed. [Recovery evidence](../results/production/2026-12-20/release/soak_snapshot_recovery.json). The failed async 96-ticks/s overload retained a +10 position after one executed hedge leg; recovery preserved it and rejected the proven-unrouted intention without blind resend. This is evidence of fail-closed reconciliation, not successful overload throughput.
