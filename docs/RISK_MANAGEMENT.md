# Risk management and emergency controls

All local portfolio admission, state mutation and journaling are serialized by an
engine RLock and SQLite transaction. OS file locking permits one active engine
per authoritative state directory. This is portfolio-wide atomic reservation
within that local authority, not distributed risk consensus.

Controls include order quantity/value, instrument worst-case position, gross/net
portfolio value, strategy gross value, outstanding count, per-second submission
and cancellation limits, daily mark-to-market loss, mark-based price collars,
monotonic client identity, pending-order self-trade checks and feed/session gates.
Opposite pending sides cannot offset each other. Pending replacement quantity
and both possible execution prices are considered before accepting new risk.
All arithmetic is bounded; absent valuations/state reject admission.

Limits are configured in `config/production/simulation.json`. Current scope is
one local account/session with instrument position and strategy gross limits.
Separate strategy net/position limits, multi-currency consolidation and remote
session/global risk aggregation remain incomplete. Conservative valuation is
based on current local marks, not a full independent market risk service.

Example limits use integer price ticks and shares. Notional, cash and PnL are
in price-ticks times shares; Nasdaq ITCH prices use 0.0001 USD per tick. The
synthetic fixtures use prices near 100 ticks, not real AAPL dollar prices.
Do not interpret the example numeric limits as dollar amounts or as a reviewed
live risk policy. Instruments with different currencies/multipliers need
normalization that this local profile does not implement.

Kill activation sets a thread-safe admission barrier **before waiting for the
journal or transport lock**. The durable kill transition follows; active leaves
are marked pending cancel. The gateway dispatches cancellations and tracks the
remaining unresolved IDs. Already authorized requests may complete and are
still tracked. No algorithm can retract packets already transmitted.
The barrier timing and durable commit/cancellation timing are distinct.
Rearming requires explicit owner authorization, venue reconciliation and a live
session. Reconnect/restart never rearms automatically. Daily-loss breaches retain
the gate. Persistence/memory failure prevents further admission.

Tests include concurrent position reservations, rate/loss/collar failures,
replacement liability, self-trade races, kill while the journal lock is occupied,
and native cancellation acknowledgements. Financial safety still needs an
independent review before use beyond simulation.
