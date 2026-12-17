# Roadmap

The next useful step is to test how the engine behaves when packets arrive faster than it can process them. The current benchmarks feed controlled synthetic events and measure the application region after RX returns.

Planned work:

- Replay recorded market data, including bursts, sequence gaps and recovery.
- Measure sustained throughput, queue depth, drops and tail latency under load.
- Add a fixed instrument table with a separate book per symbol.
- Track acknowledgements, rejects, fills, cancels and replacements.
- Separate filled position from pending buy/sell exposure in risk checks.
- Compare AF_PACKET with AF_XDP using the same workload and timing boundaries.
- Test a supported wired NIC with VFIO and external or hardware timestamps.

A useful replay milestone would include at least one million events, per-path latency distributions, observed loss/queueing and correctness checks under pressure. A physical wire-latency result requires a separate hardware setup and measurement boundary.

The original V2 pointer is [Pulse-Order-Version-2](https://github.com/Shivfun99/Pulse-Order-Version-2). This repository's build and run instructions describe the code present here.
