# Candidate native durability and accounting

Historical candidate assessment, retained from 19 December. These components
are now connected in the [native execution owner](NATIVE_EXECUTION.md); use that
guide for current contracts, integrated modes and commands. Measurements below
describe the earlier isolated candidates.

These components are isolated candidates. The established Python/SQLite OMS,
risk controls, venue replay, coordinated financial/book snapshots and local
standby remain the active durable simulation. No existing financial guarantees
are replaced based on journal-only or accounting-only microbenchmarks.

`BinaryJournal` has one submitting thread and one writer. A bounded 1,024-record
array and short mutex protect admission. A full queue or record ceiling explicitly
rejects work without consuming its sequence. The default ceiling is one million
96-byte records; no automatic deletion, rotation or compaction is implemented.
There is no network routing API. A private owned directory, restrictive files,
no-follow opens, hardlink checks and flock fence the journal's ownership.

Records use an explicit big-endian v1 format: magic, length, monotonic sequence,
event kind, bounded 56-byte payload, zero padding and CRC32. CRC detects accidental
corruption, not a malicious owner. Recovery validates every complete record and
fails closed on gaps, changed versions, bad padding/CRC or torn tails. It does not
silently truncate damage. Complete pre-acknowledgement records can survive a crash;
an eventual OMS must reconcile them, rather than automatically resubmitting.

| Profile | Publication contract | Synchronization |
|---|---|---|
| Strict | Durability-required caller waits for its durable watermark | One record per write/fdatasync |
| Group | All durability-required acknowledgements wait for their group's watermark | Up to 64 records; default collection target 100 µs |
| Asynchronous | Enqueue may be acknowledged before write/sync | Background target 10 ms plus final close flush; not a guaranteed maximum loss window |

All profiles propagate write/sync failure to waiters and reject later work.
Close drains the writer before releasing ownership. Asynchronous acknowledged
records after the last successful sync can be lost; a delayed filesystem can
make the time window exceed its configured target. Even strict/group guarantees
depend on the operating system/filesystem/device sync contract. SIGKILL tests are
not power-loss certification. The isolated benchmark reports enqueue, observed
durable completion, sync/write totals and the maximum observed uncommitted count.
Its async throughput is intentionally flush-paced, not a maximum-capacity claim.

`journal_snapshot` captures a synced sequence and duplicates the open descriptor
under the admission mutex. A worker copies only that immutable append-only prefix,
validates records, syncs a temporary file and atomically publishes a **new** name.
Existing targets are never overwritten. Restore checks the header, exact length,
capacity and every record before publishing a fresh WAL. A duplicate descriptor
pins the inode and ownership lock until copying finishes. Snapshot copy/sync does
not hold the trading admission mutex. Concurrent appends and restoration are
tested under TSan. Orphan temporary files after a process crash require inspection;
there is no automatic retention cleanup. This is a journal prefix snapshot, not
an associated financial/market/venue recovery bundle.

`FinancialAccount` provides checked integer cash, signed cost, position, realized
and unrealized PnL. It handles partial closes and crossing between long and short,
using quotient/remainder arithmetic to preserve rounded cost allocation without
overflow. Failed operations leave the account unchanged. It deliberately caps
position magnitude at one billion and rejects signed-minimum arithmetic results.
One hundred thousand randomized fills match a separate Python Fraction model.
The kernel has no execution deduplication or order leaves validation: the caller
must supply those before publishing. It is not a native OMS or full risk engine.

```bash
./scripts/production_validate.sh --profile durable-performance --cpu 4
./scripts/production_validate.sh --profile native-performance --cpu 2
./scripts/production_validate.sh --profile fuzz --fuzz-seconds 300 --cpu 3
```

The [SQLite durability documentation](https://www.sqlite.org/pragma.html#pragma_synchronous)
explains why FULL and NORMAL WAL contracts must remain separate. The active client
and venue retain FULL commits. Candidate group commit has not been connected to
those APIs, and no native tick-to-fill durability improvement is claimed.
