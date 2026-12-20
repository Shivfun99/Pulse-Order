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
| core | baseline | 268744780 | True | 62.514381484 |
| core | pooled | 268744780 | True | 56.396595076 |
| core | pooled | 268744780 | True | 41.442241036 |
| core | baseline | 268744780 | True | 46.059561902 |
| core | baseline | 268744780 | True | 35.748124077 |
| core | pooled | 268744780 | True | 35.548289706 |
| core | pooled | 268744780 | True | 59.197639059 |
| core | baseline | 268744780 | True | 36.034606095 |
| core | baseline | 268744780 | True | 45.240469406 |
| core | pooled | 268744780 | True | 35.829585635 |
| throughput | uninstrumented | 268744780 | True | 25.892713697 |
| exchange | simulated | 100000 | PASS | 0.173441 |
| exchange | simulated | 100000 | PASS | 0.177671 |
| exchange | simulated | 100000 | PASS | 0.175226 |
| exchange | simulated | 100000 | PASS | 0.174047 |
| exchange | simulated | 100000 | PASS | 0.172961 |
| load | rate10000 | 1000 | PASS | 0.110205 |
| load | rate50000 | 5000 | PASS | 0.110144 |
| load | rate100000 | 10000 | PASS | 0.110217 |
| load | rate250000 | 25000 | PASS | 0.110252 |
| load | rate500000 | 50000 | PASS | 0.110486 |
| load | rate1000000 | 100000 | PASS | 0.110261 |
| load | rate2000000 | 200000 | PASS | 0.110218 |
| load | rate5000000 | 500000 | PASS | 0.152784 |
| load | rate10000000 | 1000000 | PASS | 0.270168 |
| load | rate10000 | 1000 | PASS | 0.110124 |
| load | rate50000 | 5000 | PASS | 0.110182 |
| load | rate100000 | 10000 | PASS | 0.110184 |
| load | rate250000 | 25000 | PASS | 0.11021 |
| load | rate500000 | 50000 | PASS | 0.110254 |
| load | rate1000000 | 100000 | PASS | 0.11024 |
| load | rate2000000 | 200000 | PASS | 0.11023 |
| load | rate5000000 | 500000 | PASS | 0.177462 |
| load | rate10000000 | 1000000 | PASS | 0.291725 |
| load | rate10000 | 1000 | PASS | 0.110165 |
| load | rate50000 | 5000 | PASS | 0.110138 |
| load | rate100000 | 10000 | PASS | 0.110145 |
| load | rate250000 | 25000 | PASS | 0.110179 |
| load | rate500000 | 50000 | PASS | 0.110243 |
| load | rate1000000 | 100000 | PASS | 0.111098 |
| load | rate2000000 | 200000 | PASS | 0.110198 |
| load | rate5000000 | 500000 | PASS | 0.134946 |
| load | rate10000000 | 1000000 | PASS | 0.270068 |
| load | rate10000 | 1000 | PASS | 0.110044 |
| load | rate50000 | 5000 | PASS | 0.11016 |
| load | rate100000 | 10000 | PASS | 0.110202 |
| load | rate250000 | 25000 | PASS | 0.110206 |
| load | rate500000 | 50000 | PASS | 0.110239 |
| load | rate1000000 | 100000 | PASS | 0.110293 |
| load | rate2000000 | 200000 | PASS | 0.110267 |
| load | rate5000000 | 500000 | PASS | 0.144764 |
| load | rate10000000 | 1000000 | PASS | 0.271783 |
| load | rate10000 | 1000 | PASS | 0.1101 |
| load | rate50000 | 5000 | PASS | 0.11015 |
| load | rate100000 | 10000 | PASS | 0.11017 |
| load | rate250000 | 25000 | PASS | 0.110158 |
| load | rate500000 | 50000 | PASS | 0.110332 |
| load | rate1000000 | 100000 | PASS | 0.110297 |
| load | rate2000000 | 200000 | PASS | 0.110265 |
| load | rate5000000 | 500000 | PASS | 0.153075 |
| load | rate10000000 | 1000000 | PASS | 0.274652 |
| load | burst64_backpressure | 100000 | PASS | 0.0353132 |
| load | burst64_drop | 15579 | PASS | 0.0220268 |

## Component latency

| Variant / component | Samples | p50 ns | p99 ns | p99.9 ns | Maximum ns |
|---|---:|---:|---:|---:|---:|
| baseline / itch_parse | 1502179 | 30 | 161 | 330 | 49282 |
| baseline / book_combined | 1502179 | 170 | 1883 | 6332 | 58279 |
| baseline / risk_submit | 71613 | 30 | 201 | 521 | 18545 |
| baseline / order_encode | 71613 | 20 | 81 | 300 | 7314 |
| baseline / tick_to_trade_order_ready | 71613 | 451 | 2435 | 8747 | 52579 |
| baseline / tick_to_trade_no_order | 1430566 | 401 | 2304 | 8616 | 71644 |
| baseline / best_bid_ask | 1502179 | 20 | 210 | 481 | 24175 |
| pooled / itch_parse | 1502179 | 30 | 170 | 341 | 42249 |
| pooled / book_combined | 1502179 | 171 | 1874 | 6302 | 81002 |
| pooled / risk_submit | 71613 | 30 | 200 | 531 | 21470 |
| pooled / order_encode | 71613 | 20 | 90 | 300 | 8165 |
| pooled / tick_to_trade_order_ready | 71613 | 461 | 2505 | 8566 | 55694 |
| pooled / tick_to_trade_no_order | 1430566 | 401 | 2294 | 8707 | 84359 |
| pooled / best_bid_ask | 1502179 | 20 | 190 | 471 | 31659 |
| uninstrumented / itch_parse | 0 |  |  |  | 0 |
| uninstrumented / book_combined | 0 |  |  |  | 0 |
| uninstrumented / risk_submit | 0 |  |  |  | 0 |
| uninstrumented / order_encode | 0 |  |  |  | 0 |
| uninstrumented / tick_to_trade_order_ready | 0 |  |  |  | 0 |
| uninstrumented / tick_to_trade_no_order | 0 |  |  |  | 0 |
| uninstrumented / best_bid_ask | 0 |  |  |  | 0 |
| simulated / sim_match_completion | 100000 | 110 | 160 | 181 | 14237 |
| simulated / sim_ack_generation | 100000 | 20 | 21 | 30 | 5099 |
| simulated / sim_first_fill_generation | 100000 | 50 | 70 | 81 | 14167 |

## Repetition variation and allocation comparison

- baseline book_combined: 5 runs; per-run p50 range 160.0–170.0 ns; median of p50 values 161.0 ns.
- pooled book_combined: 5 runs; per-run p50 range 161.0–171.0 ns; median of p50 values 170.0 ns.
- baseline tick_to_trade_order_ready: 5 runs; per-run p50 range 421.0–461.0 ns; median of p50 values 441.0 ns.
- pooled tick_to_trade_order_ready: 5 runs; per-run p50 range 431.0–471.0 ns; median of p50 values 451.0 ns.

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
./scripts/benchmark_all.sh --dataset Data/nasdaq_full.bin --symbol AAPL --cpu 0 --producer-cpu 1 --repetitions 5 --components core,exchange,load --skip-build --reference-result results/local/benchmark_audit/aapl_full_reference/counts.json --output-dir results/local/complete_aapl_20261219
```

All reported durations retain timer overhead. There is no subtraction or claim of physical one-way delay from asymmetric RTT.
