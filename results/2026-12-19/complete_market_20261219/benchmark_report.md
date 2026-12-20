# Pulse Order benchmark report

Status: OFFLINE_COMPLETE

This is an engineering benchmark, not a certification of production readiness.

## Dataset and environment

Dataset: `/home/shiv/Pulse-Order/Data/nasdaq_full.bin`; bytes: 8,251,407,909.
SHA-256: `5d81c2e14a0f748b29c674b6a342796932702034b4dd341e39e9a9ec5bac610f`.
Provenance: Consistent with official 2019-12-30 archive: 64 KiB prefix, full CRC and ISIZE match; trusted full SHA-256 comparison unavailable.
CPU: 0; producer CPU: 1; repetitions requested: 5.
See environment.txt and environment_samples.json for compiler, kernel, Git working state, CPU/cache/NUMA, governor, sampled frequencies and temperatures.

## Architecture and boundaries

Streaming ITCH framing → validated decoded event → per-symbol full-depth displayed book with observable FIFO priority → atomic top-five view → existing imbalance strategy → existing client order/risk manager → existing binary order codec.
Orders are benchmark examples. Trading is suppressed outside the regular session or while the symbol is not in trading state T. Immediate synthetic ACK/fills occur after the measured order-ready interval; this is not a historical execution backtest.
Independent simulated venue: fixed storage, market/limit, best price then arrival priority, partial fills, cancel, replace and bounded reports. Its timings are simulated computation, not Nasdaq execution.

Isolated stage timers exclude disk I/O. The raw-message-to-order-ready interval is continuous and includes decoding, reconstruction, snapshot, strategy, risk and encoding; it does not submit a physical packet. Order/no-order distributions are separate.
Instrumented stage intervals contain timer reads/callback costs. Full-file uninstrumented runs quantify throughput without those probes. Native CSV quantiles use a deterministic uniform reservoir; extrema, mean and population standard deviation cover all observed intervals. Raw .u64 files are retained little-endian uint64 nanoseconds on this x86 host. Quantiles are sample estimates, not exact ranks of every event. p99.9 needs >=10,000 retained samples; p99.99 needs >=100,000. Blank cells mean insufficient retained samples.

Load tests use actual decoded historical prefixes after regular-market open and 10,000 post-open book warmup events. A bounded 8192-entry SPSC queue connects independently pinned producer/consumer threads. Latency starts at each intended arrival; producer lateness, enqueue-to-dequeue residence and completion are separate. Backpressure delays processing rather than shifting the intended schedule. Drop mode suppresses book/strategy processing after a gap rather than consuming inconsistent deltas.

## Completed runs

| Kind | Variant | Records/events | EOF / status | Wall seconds |
|---|---|---:|---|---:|
| core | baseline | 268744780 | True | 266.903107277 |
| core | pooled | 268744780 | True | 286.020968873 |
| throughput | uninstrumented | 268744780 | True | 204.449828425 |
| throughput | uninstrumented | 268744780 | True | 223.456131119 |
| throughput | uninstrumented | 268744780 | True | 210.634123059 |
| throughput | uninstrumented | 268744780 | True | 211.343850756 |
| throughput | uninstrumented | 268744780 | True | 210.076412055 |

## Component latency

| Variant / component | Samples | p50 ns | p99 ns | p99.9 ns | Maximum ns |
|---|---:|---:|---:|---:|---:|
| baseline / itch_parse | 263231937 | 30 | 200 | 411 | 95980 |
| baseline / book_combined | 263231937 | 381 | 2134 | 5229 | 98105702 |
| baseline / risk_submit | 10712816 | 31 | 260 | 581 | 75953 |
| baseline / order_encode | 10712816 | 20 | 40 | 190 | 69681 |
| baseline / tick_to_trade_order_ready | 10712816 | 712 | 3747 | 8276 | 2843968 |
| baseline / tick_to_trade_no_order | 252519121 | 611 | 3176 | 7114 | 98108558 |
| baseline / best_bid_ask | 263231937 | 20 | 200 | 761 | 86693 |
| pooled / itch_parse | 263231937 | 30 | 130 | 331 | 86693 |
| pooled / book_combined | 263231937 | 481 | 2245 | 5310 | 82276501 |
| pooled / risk_submit | 10712816 | 31 | 251 | 571 | 44313 |
| pooled / order_encode | 10712816 | 20 | 40 | 191 | 38733 |
| pooled / tick_to_trade_order_ready | 10712816 | 811 | 3697 | 7895 | 3032231 |
| pooled / tick_to_trade_no_order | 252519121 | 692 | 3216 | 7254 | 82279837 |
| pooled / best_bid_ask | 263231937 | 20 | 201 | 702 | 3020730 |
| uninstrumented / itch_parse | 0 |  |  |  | 0 |
| uninstrumented / book_combined | 0 |  |  |  | 0 |
| uninstrumented / risk_submit | 0 |  |  |  | 0 |
| uninstrumented / order_encode | 0 |  |  |  | 0 |
| uninstrumented / tick_to_trade_order_ready | 0 |  |  |  | 0 |
| uninstrumented / tick_to_trade_no_order | 0 |  |  |  | 0 |
| uninstrumented / best_bid_ask | 0 |  |  |  | 0 |

## Repetition variation and allocation comparison

- baseline book_combined: 1 runs; per-run p50 range 381.0–381.0 ns; median of p50 values 381.0 ns.
- pooled book_combined: 1 runs; per-run p50 range 481.0–481.0 ns; median of p50 values 481.0 ns.
- baseline tick_to_trade_order_ready: 1 runs; per-run p50 range 712.0–712.0 ns; median of p50 values 712.0 ns.
- pooled tick_to_trade_order_ready: 1 runs; per-run p50 range 811.0–811.0 ns; median of p50 values 811.0 ns.

Allocator modes retain identical data structures and semantics; counts/digests must match before comparing speed. Pooled mode is opt-in and is not declared universally faster based on one median. See order_resource_allocations and byte counters in native counts.json for direct allocation evidence.

## Correctness and profiling

See correctness_report.json, tests.txt, per-run counts.json, profiling_report.md and raw distributions. Full-day correctness runs explicitly report EOF; prefix stress workloads are not full-day validation. Sanitizer evidence is recorded separately from Release measurements.

## Network and unresolved limits

AF_XDP integrated engine: NOT_MEASURED. Privileged integrated engine run pending
**Physical wire latency: NOT MEASURED. Real external exchange execution latency: NOT MEASURED.** No live exchange/broker connection is configured. Generic/copy mode retains the Linux driver and kernel copies; native/zero-copy and VFIO remain unavailable on this platform.
No governor, turbo, firmware, DMA/IOMMU, IRQ or kernel security settings were changed. A pinned laptop CPU is not an isolated CPU; background work, dynamic frequency and thermals can affect results. Frequency/temperature samples do not prove the absence of in-run throttling. Throughput from instrumented, verified and uninstrumented modes has different overhead and is labelled accordingly.

## Charts and reproduction

Charts: GENERATED. Files are under charts/.
```bash
./scripts/benchmark_all.sh --dataset Data/nasdaq_full.bin --full-market --cpu 0 --producer-cpu 1 --repetitions 5 --instrumented-repetitions 1 --uninstrumented-repetitions 5 --components core --skip-build --reference-result results/local/benchmark_audit/full_market_reference/counts.json --output-dir results/local/complete_market_20261219
```

All reported durations retain timer overhead. There is no subtraction or claim of physical one-way delay from asymmetric RTT.
