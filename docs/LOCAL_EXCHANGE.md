# Local exchange simulator

Run an order lifecycle on one laptop, without Ethernet hardware or a brokerage account:

```bash
cmake -S . -B build-core -DCMAKE_BUILD_TYPE=Release -DPULSEBOOK_ENABLE_DPDK=OFF
cmake --build build-core --parallel
ctest --test-dir build-core --output-on-failure
./build-core/pulsebook_exchange_scenarios
```

The demo submits a buy for 10 shares, receives acceptance, fills 4 shares, requests cancellation, fills another 4 while cancellation is pending, then cancels the remaining 2. It also demonstrates exchange rejection and selling the filled eight shares. Final filled position, outstanding count and pending exposure must all be zero.

## Replay the Nasdaq file

```bash
./build-core/pulsebook_itch_replay --file Data/nasdaq_full.bin \
  --symbol AAPL --simulate
```

For a shorter run with injected rejections:

```bash
./build-core/pulsebook_itch_replay --file Data/nasdaq_full.bin \
  --symbol AAPL --simulate --max-events 100000 --reject-every 7
```

The normal DPDK-enabled `build` directory includes both executables too.

| Setting | Default | Behavior |
|---|---:|---|
| `--ack-delay-us` | 50 | Delay from submission to exchange acceptance or rejection |
| `--fill-delay-us` | 50 | Delay from acceptance to first fill attempt, and between attempts |
| `--cancel-after-us` | 1000 | Order age at which the client sends cancellation if still active |
| `--reject-every` | 0 | Reject every Nth submission; zero disables injection |
| Cancel response delay | 100 µs | Configurable in `ExchangeConfig` |
| Fill chunk | 4 shares | Maximum shares per execution report; configurable in `ExchangeConfig` |

All delays use virtual time from selected-symbol ITCH timestamps. Replay still runs as fast as the CPU can process it. Scheduled events and order expiry run across market-data gaps, using the previous book before installing the next snapshot. Events due exactly at a snapshot timestamp run before that snapshot. Regressing historical timestamps are clamped to the current simulator clock and counted. Zero ACK/fill delays are supported; order lifetime must be positive. CLI delays are limited to 60 seconds.

## Order state and accounting

`TradingEngine` owns a fixed-capacity `OrderManager`. Each emitted order reserves worst-case buy or sell exposure and its limit-price notional. Acceptance leaves those reservations in place. An execution moves only its filled quantity from pending exposure into signed filled position. Rejection or confirmed cancellation releases the unfilled remainder. Sending a cancellation releases nothing because an execution can arrive before the exchange processes it. Full execution can win this race, followed by a cancel rejection.

Risk checks consider pending buys and sells separately: an unfilled sell cannot offset the risk of an unfilled buy. The kill switch prevents new orders while allowing reports and cancellations to reconcile existing orders. Notional is a submission-time check: absolute filled position valued at the candidate order price plus gross pending limit-price notional. It is not continuous mark-to-market, buying power, cash or P&L accounting.

Reports carry order IDs and sequences. Unknown IDs, stale/duplicate sequences, invalid quantities, fill prices outside the limit and illegal state transitions cannot change accounting. Terminal records are recycled when capacity is needed; IDs remain strictly increasing, and very late reports for recycled orders are unknown. A filled order with an unresolved cancellation retains its slot until the response arrives. The report queue is bounded; callers drain and retry when it is full.

At EOF or the event limit, the session cancels remaining orders and processes outstanding responses. Remaining pending quantities, reserved notional and outstanding count must be zero. Filled position can remain nonzero; shutdown does not invent a liquidation trade. Output reconciles position against simulated BUY minus SELL executed shares.

## Matching model and measurement limits

The venue fills marketable limits against the visible opposite-side top-five levels at their quoted prices. Orders share that snapshot's finite displayed quantity, consumed in client-ID order when deadlines tie. Each changed snapshot supplies a fresh liquidity view; observed quantities can therefore become available again. Orders without available matching liquidity wait for a new snapshot. There are no passive queue-position estimates or historical queue-priority guarantees.

This is a lifecycle simulator using historical quotes. Own orders do not change the historical tape. It does not model exchange price-time priority, self-trade prevention, auctions/halts, fees, transport loss, live order entry or strategy profitability. Its execution reports are an internal model, not OUCH wire messages. Historical ITCH executions and cancellations still refer to historical market orders, not the strategy's client IDs.

The engine latency interval includes strategy evaluation, risk reservation, client order registration and outbox enqueue. Exchange matching, configured response delays and execution-report processing are outside that interval. Configured microseconds are simulated settings, not latency measurements. Re-run benchmarks after these lifecycle changes; earlier nanosecond results describe the earlier engine implementation. No local run establishes NIC kernel bypass or physical wire latency.

Without `--simulate`, replay and packet microbenchmarks explicitly apply immediate synthetic acceptance and full fills after the measured interval. That mode provides a simpler benchmark workload; it does not use delayed exchange matching.

## Validation with the supplied recording

The full AAPL simulation scanned 268,744,780 records and 1,512,179 selected book events. It accepted 42,760 client orders, produced 116,599 fill reports and confirmed 5,184 cancellations; 37 cancellations lost a race to a full fill. Another 158 strategy signals were rejected at the 64-order client capacity during bursts. Final simulated BUY/SELL fills were 168,150/218,320 shares, reconciling to a filled position of −50,170 shares. Pending BUY/SELL exposure, reserved notional and outstanding count were all zero at shutdown. These counts describe this simulator's assumptions, not trades at Nasdaq.

The tests check reservation limits, duplicate/stale reports, invalid transitions and prices, partial fills, cancellation before acceptance, fill/cancel races, finite shared liquidity, time ordering, bounded report-queue backpressure and shutdown reconciliation. Both the core and DPDK builds are tested; the core tests also pass under AddressSanitizer and UndefinedBehaviorSanitizer.
