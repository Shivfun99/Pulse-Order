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
| load | rate10000 | 100000 | PASS | 10.0105 |
| load | rate50000 | 100000 | PASS | 2.01016 |
| load | rate100000 | 100000 | PASS | 1.01021 |
| load | rate250000 | 100000 | PASS | 0.410198 |
| load | rate500000 | 100000 | PASS | 0.210218 |
| load | rate1000000 | 100000 | PASS | 0.110188 |
| load | rate2000000 | 200000 | PASS | 0.110258 |
| load | rate5000000 | 500000 | PASS | 0.29356 |
| load | rate10000000 | 1000000 | PASS | 0.565661 |
| load | rate10000 | 100000 | PASS | 10.0102 |
| load | rate50000 | 100000 | PASS | 2.01016 |
| load | rate100000 | 100000 | PASS | 1.01018 |
| load | rate250000 | 100000 | PASS | 0.410176 |
| load | rate500000 | 100000 | PASS | 0.210185 |
| load | rate1000000 | 100000 | PASS | 0.110205 |
| load | rate2000000 | 200000 | PASS | 0.110439 |
| load | rate5000000 | 500000 | PASS | 0.28506 |
| load | rate10000000 | 1000000 | PASS | 0.525935 |
| load | rate10000 | 100000 | PASS | 10.0101 |
| load | rate50000 | 100000 | PASS | 2.01022 |
| load | rate100000 | 100000 | PASS | 1.01025 |
| load | rate250000 | 100000 | PASS | 0.410208 |
| load | rate500000 | 100000 | PASS | 0.210188 |
| load | rate1000000 | 100000 | PASS | 0.110182 |
| load | rate2000000 | 200000 | PASS | 0.110254 |
| load | rate5000000 | 500000 | PASS | 0.302099 |
| load | rate10000000 | 1000000 | PASS | 0.564692 |
| load | rate10000 | 100000 | PASS | 10.0102 |
| load | rate50000 | 100000 | PASS | 2.01016 |
| load | rate100000 | 100000 | PASS | 1.01022 |
| load | rate250000 | 100000 | PASS | 0.41022 |
| load | rate500000 | 100000 | PASS | 0.210179 |
| load | rate1000000 | 100000 | PASS | 0.110184 |
| load | rate2000000 | 200000 | PASS | 0.123509 |
| load | rate5000000 | 500000 | PASS | 0.295956 |
| load | rate10000000 | 1000000 | PASS | 0.582342 |
| load | rate10000 | 100000 | PASS | 10.0102 |
| load | rate50000 | 100000 | PASS | 2.0102 |
| load | rate100000 | 100000 | PASS | 1.01016 |
| load | rate250000 | 100000 | PASS | 0.410203 |
| load | rate500000 | 100000 | PASS | 0.210173 |
| load | rate1000000 | 100000 | PASS | 0.110219 |
| load | rate2000000 | 200000 | PASS | 0.110354 |
| load | rate5000000 | 500000 | PASS | 0.189934 |
| load | rate10000000 | 1000000 | PASS | 0.546648 |
| load | burst64_backpressure | 100000 | PASS | 0.0419207 |
| load | burst64_drop | 14591 | PASS | 0.0241186 |

## Component latency

| Variant / component | Samples | p50 ns | p99 ns | p99.9 ns | Maximum ns |
|---|---:|---:|---:|---:|---:|

## Load latency tails

Intended arrival to encoded order/no-order completion, including producer lateness and queue residence. Values are medians of individual trial percentiles; the range shows per-trial p99.99 variation. These are mixed outcomes, not order-only latency. Missing tails stay blank in CSV and appear as — here.

| Workload | Runs | Minimum retained | Median achieved /s | p99 µs | p99.9 µs | p99.99 µs | p99.99 range µs | Drops / invalidated | Peak queue |
|---|---:|---:|---:|---:|---:|---:|---|---:|---:|
| rate10000 | 5 | 100,000 | 10,000 | 3.041 | 12.326 | 140.679 | 126.669–171.474 | 0 / 0 | 3 |
| rate50000 | 5 | 100,000 | 49,998 | 2.452 | 7.257 | 27.424 | 24.904–38.072 | 0 / 0 | 3 |
| rate100000 | 5 | 100,000 | 99,991 | 2.469 | 9.330 | 36.782 | 28.402–153.077 | 0 / 0 | 24 |
| rate250000 | 5 | 100,000 | 249,936 | 2.549 | 8.737 | 33.193 | 30.564–53.076 | 0 / 0 | 22 |
| rate500000 | 5 | 100,000 | 499,742 | 2.606 | 13.885 | 34.111 | 31.061–109.099 | 0 / 0 | 63 |
| rate1000000 | 5 | 100,000 | 998,915 | 3.145 | 19.906 | 38.653 | 38.471–44.540 | 0 / 0 | 52 |
| rate2000000 | 5 | 131,072 | 1,997,070 | 1215.125 | 1245.318 | 1249.869 | 56.509–13302.838 | 0 / 0 | 8192 |
| rate5000000 | 5 | 131,072 | 1,764,620 | 181897.447 | 183194.309 | 183329.266 | 79738.483–191939.827 | 0 / 0 | 8192 |
| rate10000000 | 5 | 131,072 | 1,803,460 | 450471.637 | 454090.598 | 454452.411 | 415728.820–472033.069 | 0 / 0 | 8192 |
| burst64_backpressure | 1 | 100,000 | 3,153,280 | 21555.561 | 21690.601 | 21702.587 | 21702.587–21702.587 | 0 / 0 | 8192 |
| burst64_drop | 1 | 14,591 | 1,046,270 | 4128.547 | 4162.906 | — | — | 20552 / 64857 | 8192 |

load_tail_latency.csv retains every stage/trial, sample count and delivery counter. The default minimum is 100,000 events per cached trial, allowing p99.99 estimates at every tested rate. Its approximately ten upper-tail retained observations are not a confidence guarantee. Queue capacity is 8192; backpressure can preserve all events while violating the intended rate. Drop trials omit lost/invalidated events from latency samples and must not be presented as lossless fast paths. No fixed tail-latency bound is claimed.

## Repetition variation and allocation comparison


Allocator modes retain identical data structures and semantics; counts/digests must match before comparing speed. Pooled mode is opt-in and is not declared universally faster based on one median. See order_resource_allocations and byte counters in native counts.json for direct allocation evidence.

## Correctness and profiling

See correctness_report.json, tests.txt, per-run counts.json, profiling_report.md and raw distributions. Full-day correctness runs explicitly report EOF; prefix stress workloads are not full-day validation. Sanitizer evidence is recorded separately from Release measurements.

## Network and unresolved limits

AF_XDP integrated engine: NOT_MEASURED. Network component not selected
**Physical wire latency: NOT MEASURED. Real external exchange execution latency: NOT MEASURED.** No live exchange/broker connection is configured. Generic/copy mode retains the Linux driver and kernel copies; native/zero-copy and VFIO remain unavailable on this platform.
No governor, turbo, firmware, DMA/IOMMU, IRQ or kernel security settings were changed. A pinned laptop CPU is not an isolated CPU; background work, dynamic frequency and thermals can affect results. Frequency/temperature samples do not prove the absence of in-run throttling. Throughput from instrumented, verified and uninstrumented modes has different overhead and is labelled accordingly.

## Charts and reproduction

Charts: GENERATED. Files are under charts/.
```bash
./scripts/benchmark_all.sh --dataset Data/nasdaq_full.bin --symbol AAPL --components load --repetitions 5 --stream-count 0 --load-min-samples 100000 --cpu 0 --producer-cpu 1 --skip-build --output-dir results/local/tails_aapl_20261219
```

All reported durations retain timer overhead. There is no subtraction or claim of physical one-way delay from asymmetric RTT.
