# Roadmap

Offline ITCH 5.0 replay is available through `pulsebook_itch_replay`: one symbol's order history is reconstructed into atomic top-five engine snapshots. See the [replay guide](docs/NASDAQ_REPLAY.md).

A [local exchange simulator](docs/LOCAL_EXCHANGE.md) now covers acknowledgements, rejects, partial fills, cancel races and separate filled/pending risk exposure. Use `--simulate` with replay or run `pulsebook_exchange_scenarios`.

The [complete benchmark suite](docs/COMPLETE_BENCHMARKS.md) now implements full-market historical state, exchange-clock/rate pacing, bounded SPSC load queues, bursts, explicit loss/backpressure, independent reference checks and a separate price-time venue with order replacement. The [measured report](docs/COMPLETE_BENCHMARK_REPORT.md) records full-day and load coverage. The actual AF_XDP trading-engine path is physically verified in generic/copy mode: 1,000 messages and 88 encoded orders, with 3.807 µs median descriptor-to-order-response TX publication. Repeated engine-network trials and native/zero-copy validation remain future work.

Planned work:

- Add live-feed snapshot/gap recovery and redundant-feed arbitration; current gaps fail closed.
- Add authenticated venue protocol adapters and client-level live cancel/replace reconciliation.
- Extend fair transport comparisons to identical engine payloads and instrumented boundaries.
- Test a supported wired NIC with VFIO and external or hardware timestamps.
- Add durable journaling, restart recovery, cash/P&L, fees and operational controls before live deployment.

Full-day validation now exceeds 263 million book events. Short cached rate tests and sustained streaming tests have distinct coverage; neither certifies production capacity. Physical wire latency and external-exchange execution remain unmeasured and require appropriate external instrumentation/connectivity.

The original V2 pointer is [Pulse-Order-Version-2](https://github.com/Shivfun99/Pulse-Order-Version-2). This repository's build and run instructions describe the code present here.
