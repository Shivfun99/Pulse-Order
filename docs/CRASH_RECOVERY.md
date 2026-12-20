# Journal, snapshots and crash recovery

The private state directory is owner-only (0700); database/lock/snapshot files
are 0600. SQLite WAL transactions atomically store a versioned monotonic event,
CRC32-protected event payload, current state and execution identity effects.
Only successful commit returns an outgoing intention. With `full` durability,
SQLite `synchronous=FULL` supplies its fsync durability contract; actual power-
loss behavior of the laptop/storage has not been tested. `normal` is explicitly
weaker under OS/power failure. Commit/enqueue and physical durable media are not
interchangeable claims. CRC protects against accidental corruption, not a
malicious owner rewriting files and checksums.

Startup validates database integrity, event IDs/versions/checksums, state CRC and
state/journal tip agreement. It appends a restart event, disables admission and
marks unresolved liabilities UNKNOWN. It does not resend unknown intentions.
Replay of sequenced execution history plus exact venue order/position reconciliation
is required before an authorized rearm. Pending replacements require their venue
outcome, not merely a guessed leaves count.

A separate read transaction pins a consistent SQLite snapshot without taking the
portfolio admission lock. A snapshot-only lock prevents competing publishers.
Copying uses a separate connection; fsync and atomic rename publish a versioned,
length/CRC-protected container, followed by directory fsync. The header's event ID
comes from that pinned view. The soak uses a background snapshot worker.
Synchronous snapshotting caused a measured initial soak failure and was corrected.

`Journal.snapshot`, `Journal.snapshot_bytes`, `Journal.restore` and `Journal.replay`
are actual APIs. Restore creates a new private directory, validates integrity
and then starts gated. Never overwrite the only journal copy. Tests kill isolated
processes before/after intent commit, during partial execution, cancel/replace
and snapshot publication; they also test corrupted snapshots/journals and a real
SQLite page quota failure. Artifact recovery times refer to process recovery,
not a proof of power-loss recovery.

The client SQLite snapshot alone does not include the native book or venue.
`TradingSession.checkpoint()` writes a separate native snapshot with FIFO
priorities and reconstructs a reference on load. Its SHA-256, feed sequence/session
and symbol/view maps are committed to the client journal. `export_bundle` pauses
submissions under session/gateway locks and joins client, venue and native images.
Restore checks member allowlists, sizes, hashes, journal integrity and native/client
association before Linux atomic no-replace directory publication.

`LocalExchange` stores seeds, requests and generated responses durably. Replay
rebuilds matching state and verifies response bytes. `Gateway` resumes the persisted
cursor and replays missing responses. A combined nonempty book, partial fill and
open-order bundle test verifies position, leaves, reference state and feed cursor.
Lost-ACK restart is tested separately. Startup stays killed; feed recovery remains
SYNCHRONIZING pending fresh data and reconciliation.

Snapshot/transcript ceilings, shared storage and owner trust remain limitations.
No remote exchange state is inferred from a local image. Disk-loss, hostile-owner
authentication and physical power-loss durability remain unverified.
