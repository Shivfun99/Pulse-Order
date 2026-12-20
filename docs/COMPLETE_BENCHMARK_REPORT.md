> Historical report: retain its original workload/date. Current native results and completed final soak are in [benchmark results](performance/BENCHMARK_RESULTS.md); use the [documentation index](README.md) for current guidance.

# Pulse Order: completed historical benchmark, 19 December 2026

This report records executed software benchmarks on one development laptop. It does not certify production readiness. **Physical AF_XDP generic/copy engine latency is verified:** 3.807 µs median from RX descriptor handling to order-response TX publication. Physical wire latency and real external exchange execution remain **NOT MEASURED**. The earlier echo workload is retained separately.

## Architecture and delivered scope

The new path streams BinaryFile framing → validated native ITCH event → full-depth per-symbol displayed order book/FIFO → atomic five-level strategy view → existing imbalance strategy → client identity/risk reservation → existing 48-byte binary order encoding. Orders are evaluated on every selected book event; the old changed-snapshot replay remains available. Session Q and trading action T gate orders. Immediate synthetic client ACK/full fills occur after the measured order-ready interval. These are deterministic engineering decisions, not a profitability or historical fill model.

An independent map-based reference checks every order and aggregate level periodically, not just the empty end-of-day book. A separate fixed-capacity price-time venue handles market/limit, partial/full fills, cancel/replace, rejection and bounded execution reports. Load tests connect independently pinned threads with an 8192-entry SPSC queue; streaming and cached sources, bursts, backpressure and fail-closed drop handling are implemented. AF_XDP engine packets contain actual ITCH and actual encoded orders rather than byte-for-byte echoes.

See [implementation and boundaries](COMPLETE_BENCHMARKS.md), [implementation plan](BENCHMARK_IMPLEMENTATION_PLAN.md) and [AF_XDP guide](AF_XDP_PROBE.md#actual-trading-engine-mode).

## Files and integration

| Area | Files / implementation |
|---|---|
| Historical processing | `replay/itch_decoder.hpp`, `historical_book.hpp`, `reference_book.hpp`, `trading_pipeline.hpp` |
| Risk and venue | Existing `risk_guard.hpp` gains per-order value checking; new `sim/price_time_exchange.hpp` |
| Measurement | `bench/statistics.hpp`, `spsc_queue.hpp`, `options.hpp`; historical/component/load/cache/loopback benchmark apps |
| Actual packet engine | `xdp/itch_packet_engine.hpp`, extended AF_XDP app/filter/exporter/runner, real-record packet checker |
| Reproduction | `scripts/benchmark_all.sh`, `benchmark_all.py`, `afxdp_veth_probe.py`, CMake targets |
| Validation | Independent decoder, randomized books/matching, packet engine, SPSC, statistics, replay/load/pacing and cleanup tests |
| Documentation/evidence | README, roadmap, complete methodology/report, retained CSV/JSON/logs/charts |

Existing uncommitted hardware/AF_XDP work and the older replay/simulators were preserved. All work stays on local main.

## Dataset verification

The existing input has **8,251,407,909 bytes** and **268,744,780 structurally valid records**. SHA-256: `5d81c2e14a0f748b29c674b6a342796932702034b4dd341e39e9a9ec5bac610f`.

Official archive: [12302019.NASDAQ_ITCH50.gz](https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/12302019.NASDAQ_ITCH50.gz); decoding follows the [Nasdaq ITCH 5.0 specification](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHSpecification_5.0.pdf). The official compressed object reports 3,524,013,057 bytes. Its decompressed first 65,536 bytes exactly match the local input; its gzip footer CRC32 3983557952 and ISIZE 3956440613 match the complete local CRC and size modulo 2³². Only a small prefix and footer were fetched, avoiding another multi-gigabyte copy.

This is strong consistency evidence for December 30, 2019, correcting the earlier October description. A trusted full uncompressed SHA-256 reference was unavailable; CRC is not cryptographic provenance authentication. ITCH timestamps are exchange time-of-day and carry no calendar date. Full-file SHA, CRC and official comparison evidence are retained in [local_checksum.json](../results/2026-12-19/local_checksum.json).

| Coverage | Global records | Book events | Instruments | Example orders | Reference comparisons | Reference wall seconds |
|---|---:|---:|---:|---:|---:|---:|
| AAPL | 268,744,780 | 1,512,179 | 1 | 71,710 | 2 | 39.618 |
| Full market | 268,744,780 | 263,241,937 | 8,906 | 10,712,816 | 264 | 980.271 |

Both references reached EOF with zero malformed, unsupported or timestamp-regression counts. All performance repetitions reached the same full-file counts/digests; all final active historical order counts are zero. Session markers appear in order O, S, Q, M, E, C. AAPL-only runs still validate/scan every global record; most records are skipped for that symbol. Full-market runs skip none. Type counts, skipped counts and exact session times are retained in native JSON.

The recorded event digest is a simple input-field fingerprint; it is not a cryptographic hash of all outbound orders. Independent live-state comparisons and unit fixtures provide separate correctness checks.

BinaryFile has no upstream transport sequence number. Internal ordinals, monotonic timestamps, valid lifecycles and reference agreement cannot establish that an upstream feed capture was gapless. Tracking numbers are not feed sequence numbers.

## Machine and methodology

ASUS TUF Gaming A15 FA506NCG, Ryzen 7 7445HS, six physical cores/twelve threads, one NUMA node, 16 MiB shared L3 and about 14 GiB RAM. Linux 7.0.0-48-generic, GCC 15.2.0, C++20 Release (`-O3 -DNDEBUG`); tests retain assertions. Core/consumer CPU 0 and producer CPU 1 are distinct physical cores. The powersave governor, turbo, DMA/IOMMU protections, firmware, drivers, IRQs and perf security settings were unchanged. NIC: RTL8168H/r8169, 1 Gbit/s Ethernet. Native/zero-copy XDP is unavailable; firmware blocks protected VFIO attachment.

New measurements use monotonic software clocks; no TSC conversion is needed. Warmup applies state before timing. Timer overhead is retained, not subtracted (AAPL median back-to-back cost 20 ns). Compiler barriers preserve inputs and outbound bytes. No file I/O/logging/sample allocation occurs within isolated stage intervals; order-book node/level allocations are real processing costs. Continuous tick-to-trade includes intermediate stage timer overhead. Quantiles use a deterministic uniform reservoir capped at 131,072; moments/extrema cover every observation. Raw .u64 files are retained samples, not every historical event. p99.9/p99.99 are blank when retained samples are insufficient; extreme tails remain estimates.

AAPL uses five full-day baseline and five full-day pooled instrumented runs. Full market uses one complete instrumented run per allocator plus five complete uninstrumented throughput runs, because full reference validation alone took about 16 minutes. These single-run full-market latencies have no five-run confidence claim. Component, cached load, sustained streaming and loopback trials have five independent repetitions. All CPU/memory/throughput values in CSV/JSON retain their individual trial scope.

This is a working laptop, not an isolated benchmark host. Development/build activity occurred during portions of the long replay measurements. CPU pinning does not eliminate interrupts, SMT/shared-cache interference, scheduling or thermals. Frequency/temperature snapshots and zero observed sampled CPU migrations cannot prove absence of throttling or transient migration. Variations are reported, and no nanosecond maximum is a hard bound.

## Requested capability checklist

| Capability | Delivered evidence / boundary |
|---|---|
| Full-day replay | Both AAPL and all-market reference runs reach EOF across 268,744,780 messages |
| Isolated 100–300 ns median book updates | AAPL 161 ns; full-market 381 ns, so the broader workload misses the 300 ns target |
| Sustained million-plus messages/s | Five complete full-market uninstrumented runs: median 1.276M records/s; five 20M-event source-inclusive trials average about 1M/s with zero loss |
| p99 / p99.9 / p99.99 under load | Five repeated trials per rate and symbol scope, minimum 100,000 events, explicit delivery accounting and per-run tail ranges; see the dedicated tail study below |
| Exchange matching and simulated execution | Independent price-time venue with market/limit, partial fills, cancel/replace, bounded reports and correctness checks; small-venue compute benchmark |
| Independent book validation | Separate order/level mutation implementation, 264 full-market comparisons and randomized fixtures |
| One-command reproduction | Release build, tests, checksum, full reference/day runs, matching, load curves, CSV/JSON/raw samples and reports |

Tail stability is measured rather than assumed. The sustained source-inclusive runs show millisecond queueing, and overload increases the backlog. This implementation does not establish a production tail bound.

## AAPL full-day latency

Default allocator. p50/p99/p99.9 are **medians of five individual runs’ percentiles**, not a merged distribution; the last column is the largest observed interval across those runs. These timers begin after a raw record is in memory and exclude disk I/O, TX, network, ACK and fill processing. Strategy includes session-gate outcomes; risk includes client registration.

| Component | Timed observations per run | p50 ns | p99 ns | p99.9 ns | Worst observed ns |
|---|---:|---:|---:|---:|---:|
| itch_parse | 1502179 | 30 | 181 | 361 | 49,282 |
| book_combined | 1502179 | 161 | 1,843 | 6,332 | 200,145 |
| best_bid_ask | 1502179 | 20 | 220 | 721 | 45,675 |
| order_reference_lookup | 1502179 | 61 | 350 | 851 | 94,878 |
| market_data | 1502179 | 231 | 1,944 | 6,512 | 200,195 |
| snapshot | 1502179 | 91 | 341 | 1,272 | 73,358 |
| strategy | 1502179 | 20 | 80 | 340 | 52,558 |
| risk_submit | 71613 | 30 | 191 | 511 | 22,362 |
| order_encode | 71613 | 20 | 100 | 300 | 7,895 |
| tick_to_trade_order_ready | 71613 | 441 | 2,435 | 8,596 | 74,610 |
| tick_to_trade_no_order | 1430566 | 391 | 2,255 | 8,516 | 201,227 |

Across the five default AAPL runs, book p50 ranged **160–170 ns** and p99 **1814–1903 ns**. Order-producing tick-to-trade p50 ranged **421–461 ns**, p99 **2394–2465 ns**, and p99.9 **8195–8747 ns**. Pooled order-ready p50 ranged 431–471 ns, so the data do not establish a repeatable pool improvement.

### Mutation by event

| Component | Timed observations per run | p50 ns | p99 ns | p99.9 ns | Worst observed ns |
|---|---:|---:|---:|---:|---:|
| book_add | 692895 | 230 | 1,774 | 6,462 | 200,145 |
| book_cancel | 1453 | 90 | 1,613 | — | 24,696 |
| book_delete | 651135 | 120 | 1,694 | 5,621 | 83,977 |
| book_replace | 96785 | 340 | 2,915 | 7,093 | 59,571 |
| book_execute | 59911 | 100 | 1,122 | 4,549 | 28,152 |

## Full-market full-day latency

One instrumented default-allocator run, same boundaries. It includes 263,231,937 timed book events after 10,000 warmup events and 10,712,816 order-producing decisions.

| Component | Timed observations per run | p50 ns | p99 ns | p99.9 ns | Worst observed ns |
|---|---:|---:|---:|---:|---:|
| itch_parse | 263231937 | 30 | 200 | 411 | 95,980 |
| book_combined | 263231937 | 381 | 2,134 | 5,229 | 98,105,702 |
| best_bid_ask | 263231937 | 20 | 200 | 761 | 86,693 |
| order_reference_lookup | 263231937 | 70 | 410 | 1,062 | 2,006,766 |
| market_data | 263231937 | 441 | 2,224 | 5,730 | 98,105,742 |
| snapshot | 263231937 | 91 | 1,002 | 2,365 | 3,012,254 |
| strategy | 263231937 | 20 | 120 | 301 | 121,067 |
| risk_submit | 10712816 | 31 | 260 | 581 | 75,953 |
| order_encode | 10712816 | 20 | 40 | 190 | 69,681 |
| tick_to_trade_order_ready | 10712816 | 712 | 3,747 | 8,276 | 2,843,968 |
| tick_to_trade_no_order | 252519121 | 611 | 3,176 | 7,114 | 98,108,558 |

Full-market book mutation p50 exceeds the 300 ns stretch target; full-market order-producing tick-to-trade remains below 1 µs p50. One book mutation exceeded 98 ms. The software measurements do not isolate the cause of that outlier; allocation/rehash and OS scheduling are candidates, not verified attribution. It rules out presenting the median as a guaranteed bound.

## Throughput and instrumentation

| Scope / mode | Trials | Median wall seconds | Wall range seconds | Median records/second | Peak RSS KiB range |
|---|---:|---:|---:|---:|---:|
| AAPL instrumented default | 5 | 45.240 | 35.748–62.514 | 5,940,362 | 40,304–40,304 |
| AAPL instrumented pooled | 5 | 41.442 | 35.548–59.198 | 6,484,803 | 40,304–40,304 |
| AAPL uninstrumented pooled | 1 | 25.893 | 25.893–25.893 | 10,379,166 | 40,304–40,304 |
| Full market instrumented default | 1 | 266.903 | 266.903–266.903 | 1,006,900 | 264,856–264,856 |
| Full market instrumented pooled | 1 | 286.021 | 286.021–286.021 | 939,598 | 265,216–265,216 |
| Full market uninstrumented pooled | 5 | 210.634 | 204.450–223.456 | 1,275,884 | 265,104–265,136 |

These are complete file-to-engine runs including disk reads, global framing/decoding, relevant reconstruction, decisions, encoding and synthetic client feedback. AAPL scanning throughput is not AAPL decision throughput. Full-market uninstrumented replay exceeds the 1M records/s stretch target on the completed runs. Instrumented paired throughput shows timer/statistics overhead; uninstrumented results select the pool, so the default-to-uninstrumented difference also changes allocator. Reference-mode throughput is separately slow because independent comparisons are deliberate correctness work. Native CPU time/utilization and RSS, and whole-process child CPU measurements where recorded, are in [throughput.csv](../results/2026-12-19/throughput.csv).

For the same pooled full-market mode, the instrumented run took 286.021 seconds versus a 210.634-second median without probes: **35.8% more wall time**. This is an observed mode comparison, not a precise causal estimate of timer cost; frequency, I/O caching and background work also varied. Earlier AAPL cached load did not record child CPU utilization; those cells remain NOT_RECORDED.

## Allocation experiment and profiling

| Scope | Default upstream allocations | Pooled upstream allocations | Default/pool book p50 ns | Default/pool order-ready p50 ns |
|---|---:|---:|---:|---:|
| AAPL | 795,714 | 16 | 161 / 170 | 441 / 451 |
| Full market | 140,270,526 | 140 | 381 / 481 | 712 / 811 |

Counters cover upstream allocations for the order-reference table/resource, not all program allocations; price-level trees and instrument state are additional. The pool reuses order storage, sharply reducing upstream allocation calls while retaining more memory. It did not consistently improve median or tail latency, so **default pooling was not enabled**. The original AAPL load suite used pooling; its archived source and reproduction annotation preserve that fact. New full-market load uses the default allocator.

`perf stat` could not access cycles/instructions because perf_event_paranoid is 4. No cache-miss, branch-miss, IPC, hardware-cycle or flamegraph figures are invented. A separate `-pg` build executed a clearly labelled **20-million-record full-market prefix**, generating [gprof flat/call-graph evidence](../results/2026-12-19/profiling/gprof.txt). Its timings are profiling data, not replacements for full-day performance results. Disassembly is retained locally at `results/local/benchmark_audit/gprof/assembly.txt`. Allocation counters, data-structure inspection and actual repeated allocator comparisons are the available evidence. The profile is instrumented and compiler inlining distorts attribution.

In the gprof prefix, sampled self-time attribution was 27.91% in historical add, 20.07% in remove, 17.34% in apply and 16.75% in snapshot. These are instrumented-profile percentages, not hardware-cycle attribution. They support focusing further work on reconstruction and snapshot traversal. Compiler assembly also confirms risk checks, strategy loads, byte-order encoding and matching work remain between timing calls; [component disassembly](../results/2026-12-19/profiling/component_assembly.txt) is retained.

Other deliberate choices: fixed strategy/order state, bounded preallocated samples/reports, aligned SPSC head/tail and acquire/release publication, batching controls, no explicit application mutex on the consumer path, and preserving real encoded bytes before timing ends. Flat hash tables, SoA, software prefetch, LTO and PGO were not adopted without controlled evidence. Tree traversal, reference lookups, node allocation, cache footprint and instrumentation remain candidates for further work; perf denial prevents hardware-counter attribution.

## Simulated exchange and isolated components

The supplemental five-trial suite uses explicit input barriers for the venue as well as risk/strategy/encoding; it supersedes the earlier AAPL simulator timings, which remain retained but are excluded from canonical latency aggregates. Matching uses a seeded 64-slot venue. ACK/first-fill generation is timed inside matching; local receipt is synchronous submission followed by report-queue consumption. There is no transport delay or real Nasdaq connection.

| Component | Timed samples/run | Median p50 ns | Median p99 ns | Median p99.9 ns |
|---|---:|---:|---:|---:|
| component_timer_overhead | 10000 | 20 | 21 | 21 |
| encoding_isolated | 100000 | 20 | 21 | 30 |
| risk_duplicate_id | 100000 | 20 | 21 | 21 |
| risk_gross_notional | 100000 | 20 | 30 | 31 |
| risk_invalid_price | 100000 | 20 | 21 | 21 |
| risk_invalid_side | 100000 | 20 | 21 | 21 |
| risk_max_order_value | 100000 | 20 | 21 | 30 |
| risk_max_quantity | 100000 | 20 | 21 | 21 |
| risk_outstanding_limit | 100000 | 20 | 21 | 21 |
| risk_pending_exposure | 100000 | 20 | 21 | 30 |
| risk_position | 100000 | 20 | 21 | 30 |
| risk_valid | 100000 | 20 | 30 | 31 |
| sim_ack_generation | 100000 | 20 | 21 | 21 |
| sim_cancel | 100000 | 20 | 21 | 30 |
| sim_client_ack_receipt | 100000 | 130 | 161 | 200 |
| sim_client_first_fill_receipt | 100000 | 150 | 181 | 221 |
| sim_first_fill_generation | 100000 | 50 | 61 | 80 |
| sim_match_completion | 100000 | 110 | 141 | 180 |
| sim_match_uninstrumented | 100000 | 30 | 50 | 80 |
| sim_replace | 100000 | 50 | 60 | 70 |
| strategy_isolated | 100000 | 20 | 31 | 31 |

## Offered load, bursts and sustained streaming

Latency begins at the absolute intended arrival, so source/producer lateness and backpressure are included instead of shifting the schedule to omit delays. Processing and queue residence are separate distributions. Achieved throughput includes sampling, queue traffic and synthetic feedback outside the processing timer; it is not the reciprocal of a component median. Drop mode reports discarded inputs and invalidates downstream processing after a sequence gap. Dropped/invalidated work has no invented completion latency. Queue/backlog are sampled peaks.

### AAPL cached prefix, pooled

Five trials per intended rate; nominal 0.1 seconds, minimum 1000 events and maximum one million events. These are short historical prefixes, not full-day throughput or a production capacity certificate.

| Intended /s | Median achieved /s | Median intended-arrival p99 µs | Max sampled queue | Max producer backlog | Drops |
|---:|---:|---:|---:|---:|---:|
| 10,000 | 10,002 | 4.988 | 2 | 0 | 0 |
| 50,000 | 49,968 | 2.843 | 2 | 0 | 0 |
| 100,000 | 99,927 | 3.162 | 99 | 97 | 0 |
| 250,000 | 249,813 | 2.839 | 18 | 19 | 0 |
| 500,000 | 499,685 | 3.304 | 78 | 17 | 0 |
| 1,000,000 | 999,117 | 22.613 | 1450 | 123 | 0 |
| 2,000,000 | 1,998,140 | 12.432 | 2287 | 221 | 0 |
| 5,000,000 | 3,505,550 | 42,054.625 | 8192 | 192,254 | 0 |
| 10,000,000 | 3,821,810 | 160,297.089 | 8192 | 646,230 | 0 |

### Full-market cached prefix, default allocator

Five trials per intended rate; nominal 0.1 seconds, minimum 1000 events and maximum one million events. These are short historical prefixes, not full-day throughput or a production capacity certificate.

| Intended /s | Median achieved /s | Median intended-arrival p99 µs | Max sampled queue | Max producer backlog | Drops |
|---:|---:|---:|---:|---:|---:|
| 10,000 | 9,998 | 12.279 | 2 | 0 | 0 |
| 50,000 | 49,964 | 5.771 | 3 | 0 | 0 |
| 100,000 | 99,888 | 5.941 | 7 | 3 | 0 |
| 250,000 | 249,787 | 8.134 | 19 | 9 | 0 |
| 500,000 | 499,556 | 21.804 | 72 | 25 | 0 |
| 1,000,000 | 999,036 | 279.703 | 822 | 62 | 0 |
| 2,000,000 | 1,506,160 | 32,612.814 | 8192 | 56,412 | 0 |
| 5,000,000 | 1,434,660 | 244,790.988 | 8192 | 342,836 | 0 |
| 10,000,000 | 1,295,400 | 665,410.717 | 8192 | 837,909 | 0 |


### Repeated p99.99 study

The newer [load tail study](../results/2026-12-19/LOAD_TAIL_REPORT.md) runs five trials at each of nine offered rates for **both AAPL and full market**, using the default allocator and at least 100,000 events per normal trial. It supplements the original short-window tables above. The [joined CSV](../results/2026-12-19/load_tail_latency.csv) publishes p99, p99.9 and p99.99, retained/sample counts, achieved rate, queue/backlog peaks, drops, gaps and invalidated events for every stage and trial. The report shows medians of per-run percentiles and their p99.99 range. The lower sample threshold permits an estimate; it does not establish confidence or stable tails. Normal backpressure trials must reconcile offered = requested = processed. Explicit burst drop tests remain separate.

All **90 new rate trials** delivered **23 million requested events**, with zero drops, invalidations or sequence gaps. The new default-allocator study qualified **1M/s for both scopes** under the stated queue/rate criterion. It uses longer low-rate trials and a different AAPL allocator from the original short study, so the change is not an isolated allocator experiment.

| New cached workload / intended rate | Median p99 µs | Median p99.9 µs | Median p99.99 µs | Per-run p99.99 range µs |
|---|---:|---:|---:|---|
| AAPL / 1M/s | 3.145 | 19.906 | 38.653 | 38.471–44.540 |
| Full market / 1M/s | 118.665 | 216.217 | 228.970 | 103.398–282.191 |
| AAPL / 2M/s | 1,215.125 | 1,245.318 | 1,249.869 | 56.509–13,302.838 |
| Full market / 2M/s | 44,157.502 | 44,449.079 | 44,498.291 | 42,379.168–46,192.979 |

These are intended-arrival-to-decision/encoding intervals, including producer lateness and queue residence. They mix order and no-order decisions and must not be labelled isolated book latency. At 2M/s, some AAPL trials and all full-market trials reached the 8192-entry queue capacity. Backpressure preserved the events, while delay increased. The [full tail tables](../results/2026-12-19/LOAD_TAIL_REPORT.md) cover all nine offered rates.

### Sustained source-inclusive full market

| Trial | Requested / processed events | Intended / achieved per second | Service seconds | Queue peak | Backlog peak | Drops / gaps |
|---|---:|---:|---:|---:|---:|---:|
| 0 | 20,000,000 / 20,000,000 | 1,000,000 / 999,990 | 20.000 | 8192 | 154,109 | 0 / 0 |
| 1 | 20,000,000 / 20,000,000 | 1,000,000 / 999,995 | 20.000 | 8192 | 94,728 | 0 / 0 |
| 2 | 20,000,000 / 20,000,000 | 1,000,000 / 999,995 | 20.000 | 8192 | 89,734 | 0 / 0 |
| 3 | 20,000,000 / 20,000,000 | 1,000,000 / 999,995 | 20.000 | 8192 | 88,039 | 0 / 0 |
| 4 | 20,000,000 / 20,000,000 | 1,000,000 / 999,994 | 20.000 | 8192 | 87,130 | 0 / 0 |
| 2M overload | 20,000,000 / 20,000,000 | 2,000,000 / 1,468,380 | 13.620 | 8192 | 5,198,059 | 0 / 0 |

These stream from the recording on the producer thread and preserve historical order; they include source decode/file work in lateness. The five 20M-event trials are sustained prefixes, distinct from the completed full-day checks. A rate is treated as an observed non-overload case only when achieved/offered is at least 0.99, no drops occur and the queue does not reach capacity. This is a practical diagnostic criterion, not a proven maximum. Full queue/backlog and increasing queue-inclusive latency identify saturation. The highest qualifying cached rate and the sustained cases bound observed performance; an exact universal maximum sustainable rate is not established.

In the original short-window study, the highest cached rate meeting that criterion in **all five trials** was **2M/s for pooled AAPL** and **1M/s for full market**; the next tested rates were overloaded. These are observed short-window points, not interpolated exact maxima. At sustained 1M/s, all five trials averaged the target without loss but reached queue capacity. Their median per-run intended-arrival p99 was **33.964 ms** (range **26.370–132.560 ms**), queue-residence p99 **6.523 ms**, and producer-lateness p99 **25.329 ms**. These independently summarized percentiles should not be added. The 2M/s streaming attempt achieved 1.468M/s with a peak intended-arrival backlog of 5.198M events.

### Burst and loss behavior

| Scope / policy | Processed | Dropped | Invalidated after gap | Achieved /s | Queue peak |
|---|---:|---:|---:|---:|---:|
| complete_aapl_20261219 / burst64_backpressure | 100,000 | 0 | 0 | 3,967,080 | 8192 |
| complete_aapl_20261219 / burst64_drop | 15,579 | 19,466 | 64,955 | 1,304,660 | 8192 |
| complete_supplement_20261219 / burst64_backpressure | 100,000 | 0 | 0 | 1,524,900 | 8192 |
| complete_supplement_20261219 / burst64_drop | 9,329 | 54,388 | 36,283 | 800,920 | 8192 |

### Warm/cold visible-book strategy

| Case | Samples/run | Median p50 ns | Median p99 ns |
|---|---:|---:|---:|
| strategy_warm_visible_book | 20000 | 20 | 40 |
| strategy_clflush_visible_book | 20000 | 120 | 290 |

The cold case explicitly CLFLUSHes all visible-book cache lines and executes MFENCE outside timing. It is a synthetic visible-state cache experiment, not an entire cold historical book or disk-cache experiment.

## Network measurements and hardware limits

| Interval | Result / p50 | Scope |
|---|---|---|
| Localhost UDP RTT | 14.998 µs median of five p50 values | 10,000 validated timed echoes/trial, 1,000 warmup, kernel loopback, two threads |
| Prior AF_XDP echo RX descriptor → TX publication | 601 ns p50, 1.703 µs p99 | Prior physical echo only, 900 timed observations |
| Prior Wi-Fi/router/Ethernet software RTT | 2.058 ms p50, 4.116 ms p99 | Includes Python, scheduling, both processes, asymmetric physical path |
| Actual-engine AF_XDP veth path | NOT MEASURED | Earlier attempt required interactive sudo authentication |
| Actual-engine physical RX descriptor → order-response TX publication | **3.807 µs p50, 9.108 µs p99** | 84 timed orders after warmup; generic/copy mode |
| Actual-engine physical RX descriptor → no-order response TX publication | 2.625 µs p50, 9.648 µs p99 | 816 timed no-order outcomes |
| Actual-engine generic-XDP software handoff → userspace | 301.536 µs p50, 893.468 µs p99 | 900 samples; redirect/copy, queues and scheduling |
| Actual-engine Wi-Fi/router/Ethernet software RTT | **1.991309 ms p50, 3.502817 ms p99** | 900 samples; 51.807851 ms maximum includes retry delay |
| Hardware-timestamped physical wire latency | NOT MEASURED | No appropriate external/hardware timestamp setup |
| Real external exchange execution | NOT MEASURED | No authenticated exchange or broker connection |

The real-record unprivileged packet-engine check processed 1,000 events, encoded 88 orders and validated 1,000 deduplicated retries. It validates software behavior, not AF_XDP kernel loading or physical performance. The later successful physical engine run processed 1,000 unique ITCH messages (943 book events and 57 other relevant messages), validated 88 encoded orders and deduplicated four retransmissions. RX, matched, TX-submitted and TX-completed counters were each 1,004; sequence gaps, AF_XDP RX drops/ring-full and invalid descriptors were zero. The driver and IP were preserved, the filter was removed and ordinary traffic passed during/after. Saved native JSON and peer samples pass the offline timing/frame/order verifiers. See [original evidence and validation](../results/2026-12-19/physical_afxdp_engine/) and [all stage distributions](AF_XDP_PROBE.md#verified-physical-trading-engine-run). This single stop-and-wait run is not sustained NIC throughput. Only 84 timed order responses remain after warmup, so their nearest-rank p99 equals the observed maximum; p99.9 and p99.99 are not reported. Four retries do not identify where delay or loss occurred. Generic/copy retains the Linux NIC driver, SKBs and packet copies; it is not native zero-copy or direct NIC DMA. Software handoff includes redirect/copy/ring/scheduling rather than pure queue residence. TX publication is not physical completion. Do not halve asymmetric RTT.

## Correctness, reliability and stretch objectives

Final Release/core **26/26**, DPDK **27/27**, and ASan+UBSan **26/26** CTests passed; see [retained logs](../results/2026-12-19/). ASan ran with `ASAN_OPTIONS=detect_leaks=0`, so this is not a LeakSanitizer claim. ThreadSanitizer passed the 100,000-item concurrent SPSC test and a 1,000-event real-data load. Randomized book and matching tests use independent models; malformed/truncated decoder tests cover all known types. Packet tests cover actual encoding, gaps, changed retries and duplicate suppression; guard tests cover identity, timing, root requirements and cleanup ownership. Full-day reference comparisons and repeatable counts/digests passed. The later user-executed physical AF_XDP generic/copy engine run passed; the earlier automated veth attempt remains blocked. Original blocked-attempt logs are preserved. No correctness failures were hidden.

| Objective | Observed outcome |
|---|---|
| Decode <100 ns p50 | Met for AAPL and full market, 30 ns |
| Book <300 ns p50 | AAPL met (161 ns); full market did not (381 ns default, one run) |
| Best prices <50 ns p50 | Met, 20 ns; timer overhead is comparable |
| Risk <100 ns p50 | Client admission/risk 30–31 ns; isolated reject cases also measured |
| Userspace order-ready <1 µs p50 | AAPL 441 ns; full market 712 ns default, one run |
| Simulated matching <1 µs p50 | See supplemental component table; small local venue only |
| Full-market replay >1M records/s | Met in uninstrumented full-day runs; instrumented pool run was below it |

Outstanding work: repeated higher-load physical engine trials, native/zero-copy on supported hardware, hardware timestamping/external connectivity, upstream feed sequence recovery, durable state/restart handling, realistic market impact/queue position, fees/cash/P&L, authentication and operational controls. No sub-microsecond median establishes those capabilities.

## Artifacts and reproduction

[Curated evidence](../results/2026-12-19/) contains canonical CSVs, summary/correctness JSON, environment/compiler/working-state records, full reference counts, final test logs, profiling and charts. Detailed original suite reports remain beside it. Full source snapshots and bounded raw sample reservoirs remain in the ignored local suite folders; the source manifests/coverage files identify what was archived. Earlier simulator evidence is retained as superseded. Raw recordings/build products are not added to Git.

Charts: [AAPL latency CDF](../results/2026-12-19/complete_aapl_20261219/charts/latency_distributions.svg), [event latency](../results/2026-12-19/complete_aapl_20261219/charts/book_events.svg), [allocator comparison](../results/2026-12-19/complete_aapl_20261219/charts/optimization.svg), [full-market throughput/load](../results/2026-12-19/complete_supplement_20261219/charts/throughput_vs_load.svg), [queue-inclusive latency/load](../results/2026-12-19/complete_supplement_20261219/charts/latency_vs_load.svg).

```bash
# Complete AAPL suite, including reference validation.
./scripts/benchmark_all.sh --dataset Data/nasdaq_full.bin --symbol AAPL

# Recorded practical full-market repetition policy.
./scripts/benchmark_all.sh --dataset Data/nasdaq_full.bin --full-market \
  --cpu 0 --producer-cpu 1 --repetitions 5 \
  --instrumented-repetitions 1 --uninstrumented-repetitions 5 \
  --stream-count 20000000 --load-min-samples 100000 \
  --components validate,core,exchange,load

# Supplemental component, load and network suite; terminal authentication first.
sudo -v
./scripts/benchmark_all.sh --dataset Data/nasdaq_full.bin --full-market \
  --components exchange,load,network --repetitions 5 \
  --stream-count 20000000 --stream-rate 1000000 --cpu 0 --producer-cpu 1

# Actual physical AF_XDP engine diagnostic, not echo mode.
sudo python3 -B scripts/afxdp_probe.py --run --engine \
  --nasdaq Data/nasdaq_full.bin --symbol AAPL \
  --build-dir build-bench --cpu 0 --peer-cpu 1
```

The original AAPL cached load used pooling; add `--load-pooled` when reproducing that subset with the current runner. Each command writes a fresh timestamped directory. Timestamp pacing was also executed on independent fixtures at 1x, 10x and 100x, plus target-rate pacing, with identical outcomes and checked minimum schedule duration. Native paced, streaming, sanitizer and profiling commands are documented in [the methodology guide](COMPLETE_BENCHMARKS.md). Everything remains uncommitted on local main; no branch, push or system-security change is part of this work.
