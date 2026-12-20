# Full historical and pipeline benchmarks

The [measured report](COMPLETE_BENCHMARK_REPORT.md) records completed runs and their
limits. This guide describes the implementation and commands. The earlier
`pulsebook_itch_replay`, delayed quote-based simulator and DPDK benchmarks remain
available; their measurement boundaries differ from this suite.

## Architecture

```mermaid
flowchart LR
    File[ITCH BinaryFile] --> Reader[Buffered streaming reader]
    Reader --> Decoder[Validated decoded event]
    Decoder --> Historical[Per-symbol full-depth historical book]
    Historical --> View[Atomic top-five strategy view]
    View --> Strategy[Imbalance decision]
    Strategy --> Risk[Client identity and risk reservation]
    Risk --> Codec[48-byte binary order ready]
    Codec --> Feedback[Synthetic ACK and fill outside timing]
    Feedback --> Risk
    Decoder --> Reference[Independent reference mutations and comparisons]
    Peer[Tagged historical packet peer] --> XDP[Selective generic XDP / copy]
    XDP --> Decoder
    Codec --> TX[AF_XDP response TX submission]
    Producer[Absolute-schedule producer] --> Queue[Bounded SPSC queue]
    Queue --> Historical
```

`replay/itch_decoder.hpp` decodes native ITCH prices, quantities and references
into integer fields. Known administrative types receive structural, length and
timestamp validation; displayed-book types receive field and lifecycle checks.
`HistoricalBook` maintains a global order-reference index, per-symbol bid/ask
price maps, aggregate quantities and intrusive FIFO links at each price. A/F add;
E/C execute at the resting display price; X reduces; D deletes; U replaces and
loses priority. R maps symbols; H updates trading state; S updates session state.
P/Q/B trade reports do not remove displayed liquidity a second time. Five-level
views are extracted from the complete reconstructed depth.
Best-price and signed-spread accessors return no value for missing/one-sided
books; a crossed historical state produces a negative spread without unsigned
underflow.

`ReferenceBook` uses separate ordered maps and a separate mutation algorithm.
Full-file verification compares every order and aggregate level every million
book events and at EOF, and validates FIFO/quantity invariants. Decoder fixtures
independently check the shared input decoder. This is stronger than comparing
only the final book, which is empty in this recording.

`TradingPipeline` maintains client strategy/order/risk state per instrument. It
uses the existing imbalance strategy, `OrderManager`, `RiskGuard` and wire codec.
Orders require regular session Q, trading action T and a complete five-level view.
Each selected book event is evaluated, including events whose visible view did
not change. This differs from the older adapter's changed-snapshot workload.
Immediate synthetic acceptance/full fills occur after the order-ready timer;
they enable repeatable processing and make no claim about historical execution.
Benchmark risk limits are deliberately generous; isolated tests exercise rejects.
The project wire order format is not OUCH or a live broker connection.

`sim/price_time_exchange.hpp` is a separate, fixed-capacity price-time venue. It
supports market/limit, price priority, FIFO ties, partial/full execution, market
remainder cancellation, cancel, replace, rejects and bounded reports. Replacement
loses priority. Pending reports cause backpressure before the next mutation.
It uses a linear best-order scan to keep the independent model straightforward.
Component timings use capacity 64 and a small seeded book; they do not establish
large-exchange performance. Local report receipt means popping the local report
queue after synchronous submission, without network transport.

## Build and run

The unified runner builds Release, runs CTest, streams/checksums the source,
performs selected benchmarks and retains configuration, source snapshots, raw
samples, JSON/CSV, reports and SVG charts. GNUplot is optional for charts.
Selecting `network` enables the AF_XDP build and requires Clang/BPF, pkg-config,
libbpf and libxdp. Selecting only `validate,core,exchange,load` disables that
build dependency; CMake, a C++20 compiler and Python 3 suffice on Linux. Existing
DPDK tools remain separate. The recording is supplied by the developer; the
runner does not download it or change CPU/driver/security settings.

```bash
./scripts/benchmark_all.sh --dataset Data/nasdaq_full.bin --symbol AAPL

# Full market: one instrumented allocator pair, five uninstrumented full days.
./scripts/benchmark_all.sh --dataset Data/nasdaq_full.bin --full-market \
  --cpu 0 --producer-cpu 1 --repetitions 5 \
  --instrumented-repetitions 1 --uninstrumented-repetitions 5 \
  --stream-count 20000000 --load-min-samples 100000 \
  --components validate,core,exchange,load
```

Defaults: CPU is the first allowed logical CPU; producer selection consults
physical package/core topology to avoid its SMT sibling. Default repetitions are
five instrumented allocator pairs, five component/load trials and one full-file
uninstrumented throughput run. `--components validate,core,exchange,load,network`
selects independent parts. `validate` performs the expensive full reference run;
`--reference-result PATH/counts.json` imports a completed reference and checks
its counts against subsequent full core runs. Keep its dataset manifest alongside
it: imported counts alone are not a new cryptographic dataset verification.
`--output-dir PATH`, `--build-dir PATH`, `--skip-build`, `--warmup N`,
`--repetitions N`, `--instrumented-repetitions N` and
`--uninstrumented-repetitions N` are implemented options. Existing output
directories are refused to preserve evidence.

```bash
# Native exchange-clock pacing; omit --max-records to reach EOF.
taskset -c 0 build-bench/pulsebook_historical_benchmark \
  --dataset Data/nasdaq_full.bin --symbol AAPL --speed 100 \
  --output results/local/paced_100x

# Target global input-record rate instead of exchange-clock pacing.
taskset -c 0 build-bench/pulsebook_historical_benchmark \
  --dataset Data/nasdaq_full.bin --full-market --rate 1000000 \
  --output results/local/paced_rate

# Twenty million streamed events at an intended million events/second.
build-bench/pulsebook_load_benchmark --dataset Data/nasdaq_full.bin \
  --full-market --stream --count 20000000 --rate 1000000 \
  --cpu 0 --producer-cpu 1 --output results/local/stream_20m
```

`--speed 1`, `10`, `100` use historical nanosecond timestamps; zero is unlimited.
`--speed` and `--rate`/runner `--message-rate` are exclusive. Single-symbol replay
still scans and paces all global input records. Native commands have no fixed
wall timeout; the unified runner records a failure if its 30-minute per-command
timeout is exceeded. Use native replay for a many-hour 1x session.

## Measurement boundaries

| Metric | Start → end |
|---|---|
| `itch_parse` | Raw ITCH available in memory → validated event |
| `book_*` | Decoded event enters reconstruction → mutations complete |
| `best_bid_ask` | Symbol/index access → best prices obtained |
| `order_reference_lookup` | Reference lookup → found or absent result consumed |
| `market_data` | Raw ITCH available → reconstruction complete |
| `snapshot` | Reconstruction complete → atomic five-level view installed |
| `strategy` | View installed → decision or session suppression |
| `risk_submit` | Decision ready → client identity/admission/reservation complete |
| `order_encode` | Approved request → outbound bytes materialized |
| `tick_to_trade_order_ready` | Raw message available → encoded order ready |
| `tick_to_trade_no_order` | Raw message available → no-order/reject/suppression return |
| `sim_*` | Local submission → matching, ACK/fill generation or local queue receipt |
| `load_processing` | Consumer begins event → decision/order ready |
| `load_queue_wait` | Producer enqueue timestamp → consumer begins event |
| `load_intended_arrival_to_order_ready` | Original intended arrival → decision/order ready |
| `producer_lateness` | Intended arrival → actual enqueue timestamp |

The continuous tick-to-trade interval includes decoding, reconstruction,
snapshot, strategy, risk and encoding where an order is produced. It excludes
disk I/O, physical TX and synthetic fills. Individual callback-timed stages
contain instrumentation costs and should not be summed to infer an untimed
pipeline. Parsing timers run on global records; single-symbol parse statistics
retain selected book events. Order and no-order completion distributions differ.
Uninstrumented full-file throughput runs remove stage probes/statistical updates;
they include framing, decoding, reconstruction, strategy, risk, encoding,
synthetic client feedback and file reads. They explicitly select the pooled
allocator, so they are not a pure same-allocator measurement of timer overhead.

Clocks are `steady_clock` / `CLOCK_MONOTONIC`; new benchmarks do not rely on TSC
calibration. Timer overhead is reported separately and retained in raw intervals.
Compiler memory barriers preserve benchmark inputs/results. Statistics allocate
fixed reservoirs before the loop and write/sort afterwards. Moments and extrema
cover all observations; quantiles estimate a deterministic uniform reservoir of
at most 131,072 samples. Raw `.u64` files contain the retained little-endian
uint64 nanosecond observations on this host, not every event of a full market day.
CSV p99/p99.9/p99.99 need at least 1,000/10,000/100,000 retained samples;
insufficient tails are blank. These thresholds do not establish statistical
confidence. AF_XDP diagnostics retain every timed packet (at most 900) and their
p99 is a small-sample diagnostic. No physical clock-accuracy claim follows from
nanosecond storage units.

## Load, caches and optimization

An independently pinned producer and consumer communicate through an 8192-entry
SPSC queue. Head/tail occupy separate cache lines; publication uses release/acquire.
The source replays actual ordered relevant ITCH messages after session Q and
10,000 post-open book warmup events. Cached mode holds at most two million decoded
events; it does not hold the multi-gigabyte recording. Streaming mode reads and
decodes on the producer thread, includes source work in arrival lateness and
reports EOF if the requested count exceeds available events.

The rate ladder is 10k, 50k, 100k, 250k, 500k, 1M, 2M, 5M and 10M/s, configurable
with `--rates`. Cached trials use `min(1,000,000, max(--load-min-samples,
rate × --load-seconds))` events. The default minimum is **100,000**, and the
nominal duration remains 0.1 seconds. The 10k/s trial therefore lasts about ten
seconds, while the 10M/s trial requests one million events. Actual service duration
is retained; overload can extend it. `--load-min-samples` accepts 1–1,000,000;
lowering it makes quick diagnostics possible but unavailable tails stay blank.

`load_tail_latency.csv` joins every processing/queue/lateness/end-to-end
distribution to its delivered, dropped and invalidated counts, queue/backlog peaks,
rate, sample coverage and accounting check. The report publishes the median of
per-trial p99/p99.9/p99.99 values and the p99.99 range across repeats. The
`tail_latency_vs_load.svg` chart plots all three tails for individual cached
trials. At least 100,000 retained samples permit a p99.99 estimate, leaving
only about ten upper-tail observations; this does not establish a confidence
interval or a stable production bound. Lost/invalidated events have no invented
latencies. The runner marks correctness failed if delivery counters do not
reconcile, a requested load count is not offered, or a backpressure trial loses
events. These checks also appear in `correctness_report.json`. Compare their counters before interpreting a fast distribution. Additional
`--stream-count`/`--stream-rate` configure a longer source-inclusive run. Native
`--burst 64` emits 64 events per scheduled batch. Backpressure retries preserve
the original intended arrival, so producer backlog and queueing are visible.
`--drop-on-full` records loss and suppresses downstream book/strategy updates after
a sequence gap. Dropped/invalidated messages are counted, not assigned invented
latencies. Ring occupancy and producer backlog are sampled peaks, not continuous
traces. Short trials locate overload; they do not prove production capacity.

`pulsebook_cache_benchmark` compares the same strategy with a warm visible book
and with every aligned visible-book cache line explicitly CLFLUSHed followed by
MFENCE outside timing. It does not flush an entire historical book or the OS page
cache. Order-resource allocation counters and repeated identical full-file
allocator comparisons test an optional PMR pool. It remains opt-in because its
allocation reduction did not consistently improve measured latency.

## Networking and reliability

See [AF_XDP engine instructions](AF_XDP_PROBE.md#actual-trading-engine-mode).
The network component runs real localhost UDP, then attempts guarded AF_XDP veth
and physical tests through `sudo -n`. Authentication blockers are saved as
NOT_MEASURED. In an interactive terminal use `sudo -v` before the unified runner,
or run the individual probe commands directly. Only successful verified reports
are imported. Generic/copy keeps the Linux NIC driver, SKBs and copies.

ITCH BinaryFile framing has no transport sequence number. Internal record
ordinals, lifecycle checks and timestamp regression counts cannot prove that an
upstream recording has no missing packets. Tracking numbers are not transport
sequence numbers. Queue/AF_XDP envelopes have explicit sequences and fail closed
after gaps; automatic live-feed recovery and redundant-feed arbitration remain
future work.

Correctness tests cover independent decoder fixtures, randomized multi-symbol
lifecycles/reference comparisons, FIFO, session gates, malformed input, matching
against a linear model, bounded reports, queue concurrency/overflow, actual
packet processing and retries, network validation and cleanup guards. Run ASan,
UBSan and TSan separately from Release measurements; see the report for executed
commands and actual outcomes. No CPU governor, IRQ routing, DMA/IOMMU, firmware,
driver binding or perf security settings are changed by this suite.

## Reproduce sanitizer and profiling checks

```bash
cmake -S . -B build-sanitize -DCMAKE_BUILD_TYPE=Debug \
  -DPULSEBOOK_ENABLE_DPDK=OFF -DPULSEBOOK_ENABLE_AF_XDP=OFF \
  -DCMAKE_CXX_FLAGS='-fsanitize=address,undefined -fno-omit-frame-pointer'
cmake --build build-sanitize --parallel 2
ASAN_OPTIONS=detect_leaks=0 ctest --test-dir build-sanitize --output-on-failure

cmake -S . -B build-tsan -DCMAKE_BUILD_TYPE=Debug \
  -DPULSEBOOK_ENABLE_DPDK=OFF -DPULSEBOOK_ENABLE_AF_XDP=OFF \
  -DCMAKE_CXX_FLAGS='-fsanitize=thread -fno-omit-frame-pointer'
cmake --build build-tsan --parallel 2 \
  --target pulsebook_test_spsc_queue pulsebook_load_benchmark
./build-tsan/pulsebook_test_spsc_queue
./build-tsan/pulsebook_load_benchmark --dataset Data/nasdaq_full.bin \
  --cpu 0 --producer-cpu 1 --count 1000 --rate 10000 \
  --output results/local/tsan_load_reproduce

cmake -S . -B build-profile -DCMAKE_BUILD_TYPE=Release \
  -DPULSEBOOK_ENABLE_DPDK=OFF -DPULSEBOOK_ENABLE_AF_XDP=OFF \
  -DBUILD_TESTING=OFF -DCMAKE_CXX_FLAGS=-pg -DCMAKE_EXE_LINKER_FLAGS=-pg
cmake --build build-profile --parallel 2 --target pulsebook_historical_benchmark
mkdir -p results/local/profile_reproduce
(
  cd results/local/profile_reproduce
  taskset -c 0 ../../../build-profile/pulsebook_historical_benchmark \
    --dataset ../../../Data/nasdaq_full.bin --full-market \
    --max-records 20000000 --no-instrumentation --output prefix_counts
  gprof ../../../build-profile/pulsebook_historical_benchmark gmon.out > gprof.txt
)
```

The profile command intentionally measures a prefix for attribution; its JSON
reports `complete_to_eof: false`. Full historical correctness/performance results
come from the separate EOF runs. ASan leak detection is disabled here; that does
not constitute a leak check. TSan exercises queue/load concurrency separately.
Use fresh output directories when repeating the native commands.
