# Roadmap

Offline ITCH 5.0 replay is available through `pulsebook_itch_replay`: one symbol's order history is reconstructed into atomic top-five engine snapshots. See the [replay guide](docs/NASDAQ_REPLAY.md).

A [local exchange simulator](docs/LOCAL_EXCHANGE.md) now covers acknowledgements, rejects, partial fills, cancel races and separate filled/pending risk exposure. Use `--simulate` with replay or run `pulsebook_exchange_scenarios`.

The next useful step is to test how the engine behaves when packets arrive faster than it can process them. The DPDK benchmarks still feed controlled synthetic events; offline replay currently runs as fast as possible without a paced queue.

Planned work:

- Add timestamp-paced replay, burst queues, sequence-gap detection and recovery.
- Measure sustained throughput, queue depth, drops and tail latency under load.
- Add a fixed instrument table with a separate book per symbol.
- Add order replacement and venue protocol adapters.
- Compare AF_PACKET with AF_XDP using the same workload and timing boundaries.
- Test a supported wired NIC with VFIO and external or hardware timestamps.

A useful replay milestone would include at least one million events, per-path latency distributions, observed loss/queueing and correctness checks under pressure. A physical wire-latency result requires a separate hardware setup and measurement boundary.

The original V2 pointer is [Pulse-Order-Version-2](https://github.com/Shivfun99/Pulse-Order-Version-2). This repository's build and run instructions describe the code present here.
