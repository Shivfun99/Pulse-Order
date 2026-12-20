# Order lifecycle and financial accounting

`production.runtime.Engine` records pending submission, live, partially filled,
pending cancel, pending replacement, filled, cancelled, rejected, expired and
unknown states. ACK is tracked independently. An intention is committed before
`Gateway` submits it to the local venue. A fill may precede ACK; a late ACK must
not recreate filled exposure. Cancellation requests release no exposure until a
venue result or a provably unsent local cancellation is recorded.

Executions are idempotent by `(session, original client ID, execution ID)` in a
persistent unique SQLite table. Identity checks survive terminal-order record
recycling. A changed duplicate halts. OUCH report cursors and recent payload
identities are committed in the same transaction as accounting. Gaps or session
changes fail closed. Partial cancellation messages reduce only the declared
quantity. Unknown identities halt admission and require reconciliation.

Accounts are keyed by strategy and instrument. Position, signed acquisition cost,
cash and realized PnL use checked signed 64-bit integer ticks. Mark-to-market PnL
is `cash + position * mark`; unrealized PnL is `position * mark - cost`.
Each order stores checked cumulative filled quantity and filled value; average
execution price is the exact rational filled value / filled quantity.
Average open-position cost is represented by signed total cost / position;
partial-closing cost is allocated with integer rounding toward zero. Final
closure releases the residual cost. This is average-cost accounting, not FIFO,
and excludes commissions, financing, corporate actions, taxes and FX.

Pending replacements retain worst-case old/new quantity and price exposure.
Fills reduce both current leaves and the outstanding replacement reservation.
A full fill of the original does not discard an unresolved replacement.
Ambiguous cancel/replace outcomes halt until venue reports reconcile them.
The internal replace API specifies desired leaves at request time; this is not
OUCH's cumulative-chain Shares field. The wire replacement adapter remains absent.

The durable simulator replays committed requests and verifies generated reports
exactly on restart. The lost-ACK regression discards replies after server commit,
restarts both sides, recovers the partial fill and confirms one submission and
an unchanged position on another reconnect. Native replacement and client replace
intent are tested independently of the incomplete OUCH replacement route.

Tests: `RuntimeTests`, `ProcessRecoveryTests`, `NativeIntegration`, and the native
`pulsebook_test_order_manager` / `pulsebook_test_price_time_exchange`.
