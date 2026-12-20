## Allocation experiment and profiling

| Scope | Default upstream allocations | Pooled upstream allocations | Default/pool book p50 ns | Default/pool order-ready p50 ns |
|---|---:|---:|---:|---:|
| AAPL | 795,714 | 16 | 161 / 170 | 441 / 451 |
| Full market | 140,270,526 | 140 | 381 / 481 | 712 / 811 |

Counters cover upstream allocations for the order-reference table/resource, not all program allocations; price-level trees and instrument state are additional. The pool reuses order storage, sharply reducing upstream allocation calls while retaining more memory. It did not consistently improve median or tail latency, so **default pooling was not enabled**. The original AAPL load suite used pooling; its archived source and reproduction annotation preserve that fact. New full-market load uses the default allocator.

`perf stat` could not access cycles/instructions because perf_event_paranoid is 4. No cache-miss, branch-miss, IPC, hardware-cycle or flamegraph figures are invented. A separate `-pg` build executed a clearly labelled **20-million-record full-market prefix**, generating [gprof flat/call-graph evidence](./profiling/gprof.txt). Its timings are profiling data, not replacements for full-day performance results. Disassembly is retained locally at `results/local/benchmark_audit/gprof/assembly.txt`. Allocation counters, data-structure inspection and actual repeated allocator comparisons are the available evidence. The profile is instrumented and compiler inlining distorts attribution.

In the gprof prefix, sampled self-time attribution was 27.91% in historical add, 20.07% in remove, 17.34% in apply and 16.75% in snapshot. These are instrumented-profile percentages, not hardware-cycle attribution. They support focusing further work on reconstruction and snapshot traversal. Compiler assembly also confirms risk checks, strategy loads, byte-order encoding and matching work remain between timing calls; [component disassembly](./profiling/component_assembly.txt) is retained.

Other deliberate choices: fixed strategy/order state, bounded preallocated samples/reports, aligned SPSC head/tail and acquire/release publication, batching controls, no explicit application mutex on the consumer path, and preserving real encoded bytes before timing ends. Flat hash tables, SoA, software prefetch, LTO and PGO were not adopted without controlled evidence. Tree traversal, reference lookups, node allocation, cache footprint and instrumentation remain candidates for further work; perf denial prevents hardware-counter attribution.

