# Local availability and fencing

Implemented local protection: one `flock` owner per authoritative private state
directory, persisted leadership epoch, admission gating on restart, and epoch
checking at the local routing boundary. Process tests prove a second process
cannot open an active engine while the first owns that directory. SIGKILL releases
the OS lock; the next owner recovers the ledger with a new epoch and remains gated.

`production.ha.Standby` copies at most 64 events per poll to a bounded private
mirror. It validates IDs, versions, CRCs, source directory identity and state tip.
Cached state becomes current only when caught up. Inactivity changes STANDBY
to FAILURE_SUSPECTED; corruption or source replacement halts. Inactivity alone
never authorizes orders. Promotion requires a caught-up mirror, suspected failure
and ownership of the original authoritative directory. It returns ACTIVE_GATED.

This is **PARTIAL high availability** using shared local authoritative storage.
The mirror is diagnostic, not an independent disk-loss authority. No multi-host
quorum, distributed partition fencing or geographic availability is implemented.
A hung owner retains the lock. Never delete a live lock or promote a copied
directory as a second independent authority.

After primary loss, preserve the journal, restart one owner, bootstrap valid market
data, replay the venue session and reconcile orders/positions. Explicitly rearm
only after UNKNOWN liabilities are resolved. The durable simulator replays its
committed history and the client resumes missing responses. Incomplete history
or any reconciliation discrepancy keeps orders blocked.

Tests cover lock contention, primary SIGKILL, delayed-primary promotion denial,
mirror corruption, gated takeover and unresolved exposure. Three measured local
takeovers took 10.04–34.85 ms from kill request to recovered gated owner. A 30 ms
inactivity timeout had already elapsed before those kills; these are not remote
failure-detection measurements. Each preserved one unresolved order with no resend.
Dual-host partitions, disk-loss recovery and sustained automatic failover remain
NOT TESTED or MISSING. No distributed failover readiness is claimed.

```bash
PYTHONPATH=scripts python3 -B -m production.ha \
  --source /absolute/private/state --replica /absolute/private/mirror
```

The CLI observes; promotion remains an explicit API/operator action.
