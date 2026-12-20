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
| exchange | simulated | 100000 | PASS | 0.178183 |
| cache | flush_book | 20000 | PASS | 0.0082257 |
| exchange | simulated | 100000 | PASS | 0.173892 |
| cache | flush_book | 20000 | PASS | 0.0079838 |
| exchange | simulated | 100000 | PASS | 0.178277 |
| cache | flush_book | 20000 | PASS | 0.0094347 |
| exchange | simulated | 100000 | PASS | 0.174007 |
| cache | flush_book | 20000 | PASS | 0.0079579 |
| exchange | simulated | 100000 | PASS | 0.177284 |
| cache | flush_book | 20000 | PASS | 0.00788107 |
| load | rate10000 | 1000 | PASS | 0.110112 |
| load | rate50000 | 5000 | PASS | 0.110211 |
| load | rate100000 | 10000 | PASS | 0.11021 |
| load | rate250000 | 25000 | PASS | 0.110158 |
| load | rate500000 | 50000 | PASS | 0.110188 |
| load | rate1000000 | 100000 | PASS | 0.110169 |
| load | rate2000000 | 200000 | PASS | 0.161921 |
| load | rate5000000 | 500000 | PASS | 0.354677 |
| load | rate10000000 | 1000000 | PASS | 0.756065 |
| load | rate10000 | 1000 | PASS | 0.110113 |
| load | rate50000 | 5000 | PASS | 0.110161 |
| load | rate100000 | 10000 | PASS | 0.11028 |
| load | rate250000 | 25000 | PASS | 0.110174 |
| load | rate500000 | 50000 | PASS | 0.110207 |
| load | rate1000000 | 100000 | PASS | 0.110206 |
| load | rate2000000 | 200000 | PASS | 0.137355 |
| load | rate5000000 | 500000 | PASS | 0.358604 |
| load | rate10000000 | 1000000 | PASS | 0.782054 |
| load | rate10000 | 1000 | PASS | 0.110105 |
| load | rate50000 | 5000 | PASS | 0.110159 |
| load | rate100000 | 10000 | PASS | 0.110125 |
| load | rate250000 | 25000 | PASS | 0.110153 |
| load | rate500000 | 50000 | PASS | 0.110204 |
| load | rate1000000 | 100000 | PASS | 0.110206 |
| load | rate2000000 | 200000 | PASS | 0.141496 |
| load | rate5000000 | 500000 | PASS | 0.355392 |
| load | rate10000000 | 1000000 | PASS | 0.780368 |
| load | rate10000 | 1000 | PASS | 0.110057 |
| load | rate50000 | 5000 | PASS | 0.110167 |
| load | rate100000 | 10000 | PASS | 0.110215 |
| load | rate250000 | 25000 | PASS | 0.110203 |
| load | rate500000 | 50000 | PASS | 0.110134 |
| load | rate1000000 | 100000 | PASS | 0.110189 |
| load | rate2000000 | 200000 | PASS | 0.154589 |
| load | rate5000000 | 500000 | PASS | 0.364846 |
| load | rate10000000 | 1000000 | PASS | 0.820326 |
| load | rate10000 | 1000 | PASS | 0.110215 |
| load | rate50000 | 5000 | PASS | 0.110198 |
| load | rate100000 | 10000 | PASS | 0.110234 |
| load | rate250000 | 25000 | PASS | 0.110195 |
| load | rate500000 | 50000 | PASS | 0.110165 |
| load | rate1000000 | 100000 | PASS | 0.110146 |
| load | rate2000000 | 200000 | PASS | 0.142873 |
| load | rate5000000 | 500000 | PASS | 0.358644 |
| load | rate10000000 | 1000000 | PASS | 0.794954 |
| load | burst64_backpressure | 100000 | PASS | 0.0756529 |
| load | burst64_drop | 9329 | PASS | 0.0217153 |
| load | streaming | 20000000 | PASS | 20.0103 |
| load | streaming | 20000000 | PASS | 20.0102 |
| load | streaming | 20000000 | PASS | 20.0102 |
| load | streaming | 20000000 | PASS | 20.0102 |
| load | streaming | 20000000 | PASS | 20.0102 |
| network | loopback |  | PASS | 0.194499 |
| network | loopback |  | PASS | 0.193448 |
| network | loopback |  | PASS | 0.194093 |
| network | loopback |  | PASS | 0.19385 |
| network | loopback |  | PASS | 0.207082 |

## Component latency

| Variant / component | Samples | p50 ns | p99 ns | p99.9 ns | Maximum ns |
|---|---:|---:|---:|---:|---:|
| simulated / sim_match_completion | 100000 | 110 | 140 | 171 | 7374 |
| simulated / sim_ack_generation | 100000 | 20 | 21 | 21 | 4608 |
| simulated / sim_first_fill_generation | 100000 | 50 | 60 | 80 | 4698 |

## Repetition variation and allocation comparison


Allocator modes retain identical data structures and semantics; counts/digests must match before comparing speed. Pooled mode is opt-in and is not declared universally faster based on one median. See order_resource_allocations and byte counters in native counts.json for direct allocation evidence.

## Correctness and profiling

See correctness_report.json, tests.txt, per-run counts.json, profiling_report.md and raw distributions. Full-day correctness runs explicitly report EOF; prefix stress workloads are not full-day validation. Sanitizer evidence is recorded separately from Release measurements.

## Network and unresolved limits

AF_XDP integrated engine: NOT_MEASURED. See network_afxdp_*.log and network.attempts for actual execution evidence and blockers
**Physical wire latency: NOT MEASURED. Real external exchange execution latency: NOT MEASURED.** No live exchange/broker connection is configured. Generic/copy mode retains the Linux driver and kernel copies; native/zero-copy and VFIO remain unavailable on this platform.
No governor, turbo, firmware, DMA/IOMMU, IRQ or kernel security settings were changed. A pinned laptop CPU is not an isolated CPU; background work, dynamic frequency and thermals can affect results. Frequency/temperature samples do not prove the absence of in-run throttling. Throughput from instrumented, verified and uninstrumented modes has different overhead and is labelled accordingly.

## Charts and reproduction

Charts: GENERATED. Files are under charts/.
```bash
./scripts/benchmark_all.sh --dataset Data/nasdaq_full.bin --full-market --components exchange,load,network --repetitions 5 --cpu 0 --producer-cpu 1 --stream-count 20000000 --stream-rate 1000000 --skip-build --output-dir results/local/complete_supplement_20261219
```

All reported durations retain timer overhead. There is no subtraction or claim of physical one-way delay from asymmetric RTT.
