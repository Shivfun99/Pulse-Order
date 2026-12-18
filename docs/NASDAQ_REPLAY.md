# Nasdaq ITCH replay

`pulsebook_itch_replay` translates a historical Nasdaq TotalView-ITCH 5.0 recording into complete top-five snapshots for the existing engine. It runs locally without DPDK, sudo or Ethernet hardware.

```text
Length-prefixed ITCH records
    → filter symbol using the stock directory
    → track individual orders and aggregate every price level
    → extract changed top-five bid/ask levels
    → replace the engine book atomically
    → strategy / risk / simulated order
```

## Build and run

From the repository root:

```bash
cmake -S . -B build-core -DCMAKE_BUILD_TYPE=Release \
  -DPULSEBOOK_ENABLE_DPDK=OFF -DPULSEBOOK_BUILD_BENCHMARKS=OFF
cmake --build build-core --parallel
ctest --test-dir build-core --output-on-failure

./build-core/pulsebook_itch_replay --file Data/nasdaq_full.bin --symbol AAPL
```

The executable is also included in the normal `build` configuration. The raw recording stays local and is ignored by Git.

A shorter run:

```bash
./build-core/pulsebook_itch_replay --file Data/nasdaq_full.bin \
  --symbol AAPL --max-events 100000
```

To pin the process and save output:

```bash
mkdir -p results/local
set -o pipefail
taskset -c 2 ./build-core/pulsebook_itch_replay \
  --file Data/nasdaq_full.bin --symbol AAPL \
  2>&1 | tee results/local/itch_aapl_cpu2.txt
```

Choose a CPU allowed by `taskset -pc $$`. Pinning does not isolate the CPU from other work.

| Option | Default | Meaning |
|---|---|---|
| `--file` | Required | Uncompressed ITCH 5.0 BinaryFile path |
| `--symbol` | `AAPL` | One symbol, resolved through the file's stock directory |
| `--max-events` | `0` | Stop after this many selected-symbol book events; zero reads to EOF |
| `--warmup` | `10000` | Exclude the first N selected book events from both timing distributions |
| `--samples` | `2000000` | Maximum samples per distribution; retain the first N after warmup |
| `--simulate` | Off | Use delayed local exchange matching and lifecycle reports |
| `--cancel-after-us` | `1000` | Cancel orders still active at this age in simulated mode |
| `--ack-delay-us` | `50` | Simulated exchange acceptance/rejection delay |
| `--fill-delay-us` | `50` | Simulated delay before/between fill attempts |
| `--reject-every` | `0` | Inject every Nth exchange rejection; zero disables |

Warmup updates still build state and run the strategy. Event limits include warmup and count selected book events rather than global records or visible snapshots. An event below the top five may change reconstructed state without invoking the engine. Outcome counters include warmup. Timing coverage reports recorded samples divided by eligible events, so a capped prefix is visible.

## Record handling

Each record has a two-byte big-endian length followed by an ITCH message. Compressed `.gz` files and network capture containers must be decoded before using this reader. Buffering keeps input memory bounded independently of file size; order state grows with active orders in the selected instrument.

The adapter resolves the stock locate from `R` directory messages rather than hardcoding a locate or treating it as a permanent instrument ID. The selected symbol is mapped to engine instrument 77. Nasdaq prices retain their integer scale of 0.0001 USD per tick. Snapshot sequence numbers count selected book events; they are local replay counters, not network feed sequence numbers.

| Messages | Book effect |
|---|---|
| `A`, `F` | Add a referenced order; aggregate its displayed shares at its price |
| `E`, `C` | Subtract executed shares from the resting order's original price level |
| `X` | Subtract cancelled shares |
| `D` | Remove the order's remaining shares |
| `U` | Remove the old order and insert the replacement, retaining its side |
| `P`, `Q`, `B` | Recognized trade reports; do not change the displayed book |
| Directory and supported administrative messages | Validate framing and maintain symbol selection; no strategy action |

All price levels are retained so deeper liquidity can move into the visible five after a deletion. Equal-price orders are aggregated before extracting depth. Missing levels are cleared. One changed snapshot causes one engine decision, avoiding decisions on partially refreshed books. The existing strategy waits for five active levels on each side before generating a signal.

The current reader recognizes the ITCH 5.0 message types in the supplied historical recording. It fails on unsupported types or unexpected sizes rather than silently skipping an unfamiliar protocol extension. Truncated records, invalid timestamps, duplicate/unknown order references, quantity underflow, conflicting symbol mapping and unrepresentable top-five quantities stop replay with a record/byte location. Start with the day's directory and order history; cutting into a recording mid-session loses required order state.

Message semantics follow Nasdaq's [TotalView-ITCH 5.0 specification](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHspecification.pdf). Calendar dates are not derived from the nanoseconds-since-midnight timestamps; preserve the original source filename/date separately.

## What latency means here

The tool uses `steady_clock` and reports mean, p50, p95, p99, p99.9 and maximum in nanoseconds:

- **Reconstruction:** selected message in memory → validation, order/price-level changes, top-five extraction and change detection. Includes map allocation where needed. Includes deep-book events even when the visible five stay unchanged.
- **Engine:** completed changed snapshot → atomic book replacement, strategy, risk and optional preallocated outbox enqueue. This is a mixed outcome distribution, including no-order and any risk-rejected decisions.
- **Timer overhead:** separate back-to-back clock reads. No overhead is subtracted from either distribution.

File reads and buffering are outside both intervals. Outbox draining, exchange matching and execution reports are outside engine timing. Engine timing includes registering a client order and reserving pending exposure. Only the engine path retains fixed storage; reconstruction uses dynamically allocated maps. Replay runs as fast as possible, without wall-clock pacing, transport queues, DPDK RX/TX or physical wire measurement. These results have different boundaries from the Ring PMD and AF_PACKET benchmarks.

The replay uses generous benchmark risk limits. Default mode explicitly accepts and fully fills each test order immediately after timing. With `--simulate`, the local venue schedules acceptance, rejection, partial fills and cancellations against observed liquidity using virtual timestamps. Filled position changes only on executions. See the [local exchange guide](LOCAL_EXCHANGE.md) for accounting and model assumptions. Trading halts and session messages do not gate the strategy; this workload does not establish trading profitability or live connectivity.

## Checked with the supplied file

The full `Data/nasdaq_full.bin` AAPL run consumed 8,251,407,909 bytes and 268,744,780 records. It reconstructed 1,512,179 AAPL book events and emitted 892,594 changed snapshots, with zero active historical AAPL orders at EOF. The original engine run generated 18,755 BUY and 24,163 SELL test orders, with no risk rejections or invalid snapshots. These are workload results, not real executed trades. Re-run to measure the engine with its new order lifecycle tracking.

Tests cover the order lifecycle, aggregation, deep-level promotion, replacement side retention, malformed records, buffer boundaries and atomic engine snapshots. The new parser/snapshot tests are also checked under AddressSanitizer and UndefinedBehaviorSanitizer.
