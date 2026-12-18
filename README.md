# Pulse Order

![Stars](https://img.shields.io/github/stars/Shivfun99/Pulse-Order?style=for-the-badge)

Pulse Order (**PulseBook** in the code) is a C++20 project for studying the processing cost of an electronic trading system. It takes market data, maintains an order book, evaluates a liquidity-imbalance strategy, reserves risk exposure and produces orders. A local exchange simulator adds acceptance, rejection, partial execution and cancellation so the engine can track what actually filled.

There are three ways to run it: synthetic packets through DPDK Ring PMD, synthetic Ethernet frames through Linux AF_PACKET/veth, and a historical Nasdaq ITCH recording reconstructed into book snapshots. All run on one Linux machine. The packet protocol is the project's own format; the offline reader supports Nasdaq ITCH 5.0.

The latest recorded CPU 0 run has a **160.301 ns median / 400.751 ns p99** for the virtual Ring PMD BUY packet path and a **3.116 µs median / 5.621 µs p99** for the kernel-backed AF_PACKET BUY path. These are application processing intervals after RX returns. The [results below](#current-measured-latency) explain the boundaries, environment and raw evidence.

## Architecture

```mermaid
flowchart TD
    Ring["Synthetic generator / DPDK Ring PMD"] --> Decode["Custom Ethernet frame validation and decode"]
    Peer["Raw-socket peer / Linux veth / AF_PACKET PMD"] --> Decode
    Decode --> Update["Single L2 level update"]
    File["Historical Nasdaq ITCH BinaryFile"] --> Reader["Buffered record reader / symbol selection"]
    Reader --> Depth["Order references and full-depth price aggregation"]
    Depth --> Snapshot["Changed top-five snapshot"]
    Update --> Book["FixedL2Book: five bids and five asks"]
    Snapshot --> Book
    Book --> Strategy["Imbalance strategy"]
    Strategy --> Admission["Risk reservation and client order registration"]
    Admission --> Outbox["Preallocated order outbox"]
    Outbox --> Encode["Custom order frame encoding / DPDK TX"]
    Outbox --> Exchange["Local exchange: virtual deadlines and quote matching"]
    Exchange --> Reports["Acceptance / rejection / fill / cancel reports"]
    Reports --> Manager["OrderManager: client order state"]
    Manager --> Risk["RiskGuard: filled position and pending exposure"]
    Risk --> Admission
```

The packet applications and the replay application share `TradingEngine`. Transport code handles packets; the engine works with integer prices, quantities and instrument IDs. Replay replaces both sides of the book atomically, so the strategy sees a complete snapshot rather than intermediate refresh states.

| Component | What it does | Storage and scope |
|---|---|---|
| `wire/` and `EngineWireAdapter` | Validate/decode market frames; encode order frames | Custom 62-byte Ethernet frame: 14-byte Ethernet header, 16-byte protocol header and 32-byte payload, excluding FCS |
| `FixedL2Book` | Maintain five bid and five ask price/quantity levels | Fixed arrays; level updates for synthetic packets, atomic replacement for replay |
| `ImbalanceStrategy` | Turn visible liquidity imbalance into BUY, SELL or NO_SIGNAL | Integer arithmetic; waits for all five levels on both sides |
| `RiskGuard` | Check quantity, position exposure, notional, outstanding count and kill switch | Filled position plus separate pending buy/sell reservations |
| `OrderManager` | Validate execution reports and reconcile client order states | Fixed-capacity records; increasing client IDs; terminal records can be recycled |
| `TradingEngine` and `PreallocatedOutbox` | Apply market data, evaluate strategy/risk and enqueue an order | Single-threaded; benchmark/replay instances have 64 client order slots and 64 outbox slots |
| `ItchReader` and `ItchAdapter` | Read length-prefixed records, resolve a symbol, reconstruct orders and aggregate every price level | Buffered file input, dynamically allocated maps; reconstruction is outside engine timing |
| `LocalExchange` and `ExchangeSession` | Schedule reports, match marketable limits and cancel expired orders | Fixed order/report storage; virtual time driven by historical timestamps |
| DPDK applications | Own packet pools, RX/TX loops and benchmark timers | Preallocated mbufs; engine processing on one selected CPU |

### From a market packet to an order

**RX** means receive; **TX** means transmit. A packet benchmark receives a synthetic market update through a DPDK port. It validates the Ethernet/protocol fields, converts the payload into a `MarketUpdate`, and applies one side/level to the book. The strategy then compares the sum of all visible bid quantities with the sum of all visible ask quantities:

```text
imbalance_bps = (bid_quantity - ask_quantity) * 10000
                / (bid_quantity + ask_quantity)
```

The default threshold is 6000 basis points: BUY at or above +6000, SELL at or below −6000, otherwise NO_SIGNAL. For example, 1000 bid shares versus 100 ask shares gives about +8181 bps and a BUY signal. The default order is a 10-share limit at the best ask for a BUY, or the best bid for a SELL. An incomplete book produces no order. This is a repeatable workload for engineering measurements; no profitability is established.

Before enqueueing, the engine checks admission limits and reserves the order's unfilled exposure. The packet app drains the outbox, encodes an order frame and calls TX. TX acceptance means the PMD accepted the packet; it does not mean an exchange accepted or filled an order. The synthetic packet benchmarks explicitly feed acceptance and full-fill reports back to the engine after the measured interval so subsequent iterations can reuse order capacity.

The engine's book, client state, reservations and outbox use fixed storage. DPDK allocates packets from a preallocated pool. Timing samples are preallocated and sorted after the run. ITCH reconstruction uses maps and can allocate; the whole application is not allocation-free.

### From a Nasdaq file to the engine

`pulsebook_itch_replay` reads an uncompressed ITCH 5.0 BinaryFile with a two-byte big-endian length before each message. A stock-directory message maps a requested ticker, such as **AAPL** (Apple), to its stock locate. ITCH is Nasdaq's market-data message format; a ticker selects the instrument within that feed.

The adapter tracks historical order references and all price levels for one symbol. It handles adds, executions, partial cancellations, deletions and replacements, then extracts the best five aggregated levels on each side. Only a changed top-five view invokes the engine. Deeper levels remain stored so they can move into view when better prices disappear. Prices retain ITCH's integer scale of **0.0001 USD per tick**.

Historical executions/cancellations change the historical book. Client execution reports separately change the strategy's own order state. The replay validates framing, message sizes, references, quantities and timestamps; malformed or unsupported data stops with a record/byte location. The recording must include the directory and the order history needed to reconstruct the book. See the [replay guide](docs/NASDAQ_REPLAY.md) for message coverage and timing details.

### Order lifecycle and risk

An emitted order starts as `PENDING_NEW`. Acceptance moves it to `LIVE`; executions can move it through `PARTIALLY_FILLED` to `FILLED`. A rejection terminates a new order. A cancel request moves an active order to `PENDING_CANCEL`; confirmation cancels its remaining quantity. A full execution can win the race and produce a later cancel rejection.

The accounting follows those reports:

| Event | Filled position | Pending exposure / outstanding count |
|---|---|---|
| Submit BUY 10 | Unchanged | Reserve 10 pending buys and one outstanding order |
| Accepted | Unchanged | Keep the reservation and outstanding count |
| Fill 4 | Increase by 4 | Reduce pending buys by 4; order remains outstanding |
| Request cancel | Unchanged | Keep all remaining reservations |
| Cancel remaining 6 | Unchanged | Release the 6 unfilled shares and close the outstanding order |
| Reject a new order | Unchanged | Release its entire reservation and close it |

Pending sells cannot offset pending buys when admitting an order: either side may execute first. Notional is checked at submission using absolute filled position valued at the candidate order's price plus gross pending limit-price notional. This is not cash, P&L or continuous mark-to-market accounting. The kill switch blocks new orders while reports/cancellations can still reconcile existing ones. Invalid, duplicate or stale reports cannot change accounting.

The local venue uses the current snapshot's finite opposite-side liquidity and emits fills of at most four shares by default. Its configured delays are 50 µs to acceptance, 50 µs before/between fill attempts and 100 µs for a cancellation response. The client requests cancellation at an order age of 1000 µs. These are **virtual-time settings**, not measured latency. Deadlines run across market-data gaps using the previous snapshot before the next one is installed.

The standalone demo illustrates the race: BUY 10 → accept at 50 µs → fill 4 at 100 µs → request cancel → fill another 4 at 150 µs → cancel the remaining 2 at 200 µs. It then demonstrates rejection and selling the eight filled shares. Replay shutdown cancels remaining active orders and checks that pending exposure and outstanding count are zero; a filled position may remain. The [local exchange guide](docs/LOCAL_EXCHANGE.md) explains matching assumptions, capacities and options.

## Current measured latency

The packet results below come from the **2026-12-18, 11:41 IST** suite on an **AMD Ryzen 7 7445HS**, with **GCC 15.2.0**, **DPDK 25.11.3**, Linux **7.0.0-48-generic** and a Release build. The DPDK engine was pinned to logical CPU 0; the raw-socket peer was scheduled normally. The logs report a 3.194 GHz TSC. See the retained [environment](results/2026-12-18/environment.txt) and [test output](results/2026-12-18/tests.txt).

Each packet distribution contains **1,000,000 measured events after 100,000 warmup events**. All five paths below completed with zero reported failures. Values are in **nanoseconds**; 1000 ns = 1 µs.

| Path | Mean | p50 | p95 | p99 | p99.9 | Maximum | Raw log |
|---|---:|---:|---:|---:|---:|---:|---|
| Ring PMD BUY baseline | 171.999 | 160.301 | 300.564 | 400.751 | 891.672 | 36,548.528 | [baseline](results/2026-12-18/ring_latency_cpu0.txt) |
| Ring PMD NO_SIGNAL | 32.446 | 30.056 | 40.075 | 110.207 | 200.376 | 6,121.478 | [regimes](results/2026-12-18/ring_regime_cpu0.txt) |
| Ring PMD BUY regime | 152.784 | 160.301 | 290.545 | 380.714 | 591.108 | 19,306.199 | [regimes](results/2026-12-18/ring_regime_cpu0.txt) |
| Ring PMD SELL regime | 128.478 | 150.282 | 200.376 | 300.564 | 450.845 | 7,073.262 | [regimes](results/2026-12-18/ring_regime_cpu0.txt) |
| AF_PACKET/veth BUY | 3242.178 | 3115.842 | 4418.284 | 5620.539 | 26,279.274 | 393,848.466 | [engine](results/2026-12-18/afpacket_latency_cpu0.txt) |

The AF_PACKET [peer log](results/2026-12-18/afpacket_generator_cpu0.txt) confirms one million measured returned orders validated with zero failures. The engine also filtered 49 invalid/unrelated frames; that counter is separate from benchmark failures. The baseline and BUY regime are separate runs of similar work, so their distributions can differ.

### Exactly what is timed

| Measurement | Start | End | Excluded work |
|---|---|---|---|
| Ring PMD BUY/SELL and baseline | RX has returned a packet | TX accepts the generated order | RX waiting, peer consumption, execution reports, physical network |
| Ring PMD NO_SIGNAL | RX has returned a packet | Engine returns a no-order decision | Order encoding/TX, since there is no order |
| AF_PACKET BUY | Returned RX packet begins application processing | TX accepts the generated order | RX polling, prior queue time, peer validation, execution reports, full round trip |
| ITCH reconstruction | Selected message is already in memory | Full-depth update, top-five extraction and change detection finish | File reads, engine and local exchange |
| Replay engine | Changed top-five snapshot is ready | Book replacement, strategy/risk, client registration and optional outbox enqueue finish | Reconstruction, exchange matching and execution-report processing |

Ring PMD uses in-memory virtual ports. AF_PACKET goes through Linux sockets and a virtual Ethernet pair, so it is kernel-backed. These results do not establish physical NIC kernel bypass, wire latency or exchange round-trip latency. RX/TX function names alone say nothing about which transport is underneath.

Packet timers use TSC reads converted with `rte_get_tsc_hz()`; replay uses `steady_clock`. Timer overhead is included without subtraction. The Ring baseline's median back-to-back timer overhead is **30.056 ns**, the same as the NO_SIGNAL median: that shortest path is close to the measurement floor. Percentiles use nearest rank. p99 means 99% of recorded samples are at or below that value; a maximum is the largest observed sample, not a guaranteed bound. CPU scheduling, frequency and background load affect tails.

The AF_PACKET generator sends one trigger and validates its reply before sending the next. Ring workloads are also controlled. These runs do not measure a sustained burst queue or establish throughput by taking the reciprocal of median latency. There is no single latency number covering packet processing, reconstruction, matching and a real exchange round trip.

### Full AAPL replay with the local exchange

A separate [full-file simulation log](results/2026-12-18/itch_aapl_exchange_full.txt) records:

| Work / outcome | Recorded value |
|---|---:|
| File consumed | 8,251,407,909 bytes |
| Global ITCH records scanned | 268,744,780 |
| Selected AAPL book events | 1,512,179 |
| Changed top-five snapshots / engine decisions | 892,594 |
| No-order decisions, including warmup | 849,676 (about 95.2%) |
| Client orders accepted by simulator | 42,760 |
| Signals rejected at risk/order-capacity admission | 158 |
| Simulated fill reports | 116,599 |
| Simulated BUY / SELL shares filled | 168,150 / 218,320 |
| Cancel confirmations / too-late cancel rejections | 5,184 / 37 |
| Final filled position | −50,170 shares |
| Pending BUY / SELL shares and outstanding orders at shutdown | 0 / 0 / 0 |
| Replay wall time | 25.2436 seconds |

This is about **10.65 million global records scanned per second** for that offline run, including file scanning, reconstruction, engine work and simulation. Most records belong to other symbols; it is not 268.7 million AAPL decisions or a measured network receive rate. Replay was a separate run without the CPU 0 packet-suite measurement conditions; its timing is not a controlled transport comparison.

| Replay measurement | Samples after warmup | Mean | p50 | p95 | p99 | p99.9 | Maximum |
|---|---:|---:|---:|---:|---:|---:|---:|
| ITCH reconstruction | 1,502,179 | 363.250 ns | 250 ns | 891 ns | 1674 ns | 6352 ns | 71,524 ns |
| Engine snapshot → decision | 885,632 | 63.119 ns | 60 ns | 110 ns | 160 ns | 510 ns | 33,453 ns |

The engine distribution mixes order, no-order and admission-rejected outcomes. Its **60 ns median** describes that workload; BUY/SELL-only packet distributions above measure more work. The first 10,000 selected book events are warmup, and both replay distributions retained every eligible sample in this run. Timer overhead had a 30 ns median. Simulator delays and fill counts follow a quote-liquidity model, not actual exchange executions.

Original, earlier-engine results remain in [results/level3](results/level3/) and the [historical results guide](docs/level3/FINAL_RESULTS.md). The current table uses the evidence retained under [results/2026-12-18](results/2026-12-18/). New routine runs stay ignored under `results/local/`.

## Build and test

You need Linux, a C++20 compiler, CMake 3.22+, pkg-config and DPDK with the Ring PMD. AF_PACKET additionally needs the AF_PACKET PMD, iproute2 and sudo. On Ubuntu:

```bash
sudo apt update
sudo apt install build-essential cmake ninja-build pkg-config dpdk dpdk-dev libdpdk-dev iproute2

cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build --parallel
ctest --test-dir build --output-on-failure
```

The current DPDK build has 14 tests. They cover wire formats, malformed packets, engine outcomes, atomic snapshots, ITCH order reconstruction, risk reservations, report validation, cancel races, finite simulated liquidity, report-queue backpressure and shutdown reconciliation. Release tests keep assertions enabled. The core tests also passed under AddressSanitizer and UndefinedBehaviorSanitizer.

To build and test without DPDK or sudo:

```bash
cmake -S . -B build-core -DCMAKE_BUILD_TYPE=Release \
  -DPULSEBOOK_ENABLE_DPDK=OFF -DPULSEBOOK_BUILD_BENCHMARKS=OFF
cmake --build build-core --parallel
ctest --test-dir build-core --output-on-failure
./build-core/pulsebook_exchange_scenarios
```

Select an allowed CPU for DPDK tests. CPU 0 is the default; if needed, pass `-DPULSEBOOK_TEST_CPU=2` when configuring. `taskset -pc $$` shows the allowed CPU set. The benchmark runner sets the test CPU from its requested CPUs automatically.

## Run the latency suite

For every implemented packet latency path on CPU 0:

```bash
./scripts/benchmark.sh --all --cpus 0
```

For CPUs 0 and 2, use `--cpus 0,2`. Omit `--cpus` to use the first allowed CPU. The runner builds Release binaries, checks correctness, runs each path sequentially and saves logs plus environment details to `results/local/<timestamp>_<pid>/`.

AF_PACKET prompts for sudo, creates a private `pb_peer` ↔ `pb_eng` veth pair and removes it on exit. Run from a normal terminal. If a previous interrupted run left that pair behind, remove it with `./scripts/level3/remove_veth_afpacket.sh` before retrying. No physical interface needs binding for these software tests.

For Ring PMD only, without sudo:

```bash
./scripts/benchmark.sh --cpus 0
```

Each path has 100,000 warmup events and one million measured events. Output includes mean, p50, p95, p99, p99.9, maximum and failure counters. See the [benchmark guide](docs/BENCHMARKS.md) for manual commands and troubleshooting.

## Replay Nasdaq data and simulate orders

Place your uncompressed recording at `Data/nasdaq_full.bin`. Recordings are local inputs and are not distributed with the repository. The following commands use the DPDK-enabled build; the same tools are available in `build-core`.

```bash
# Engine benchmark with immediate synthetic acceptance and full fills.
./build/pulsebook_itch_replay --file Data/nasdaq_full.bin --symbol AAPL

# Delayed local exchange, partial executions, cancels and position accounting.
./build/pulsebook_itch_replay --file Data/nasdaq_full.bin --symbol AAPL --simulate

# Shorter simulation with every seventh submitted order rejected by the venue.
./build/pulsebook_itch_replay --file Data/nasdaq_full.bin --symbol AAPL \
  --simulate --max-events 100000 --reject-every 7

# Deterministic lifecycle demo, with no recording required.
./build/pulsebook_exchange_scenarios
```

| Replay option | Default | Meaning |
|---|---|---|
| `--file` | Required | Uncompressed, length-prefixed ITCH 5.0 file |
| `--symbol` | `AAPL` | One ticker selected through the stock directory |
| `--max-events` | `0` | Selected book-event limit, including warmup; zero reads to EOF |
| `--warmup` | `10000` | Selected book events excluded from timing, still applied to state |
| `--samples` | `2000000` | Maximum retained samples per distribution; first eligible samples kept |
| `--simulate` | Off | Enable delayed local exchange matching and reports |
| `--ack-delay-us` | `50` | Virtual acceptance/rejection delay |
| `--fill-delay-us` | `50` | Virtual delay before/between fill attempts |
| `--cancel-after-us` | `1000` | Order age at which the client requests cancellation |
| `--reject-every` | `0` | Inject every Nth venue rejection; zero disables injection |

Exchange-specific options require `--simulate`. Replay runs as fast as possible while the simulator uses feed timestamps as its clock. It does not sleep until historical arrival times. Local `.bin` and `.gz` files under `Data/` are ignored by Git; decompress `.gz` input before replay. Date provenance comes from the recording source, since ITCH timestamps encode time of day rather than a calendar date.

## Project layout

| Path | Contents |
|---|---|
| `include/pulsebook/book/`, `strategy/`, `risk/` | Book, signal evaluation and exposure checks |
| `include/pulsebook/order/`, `engine/` | Client lifecycle, execution reports, outbox and shared engine |
| `include/pulsebook/replay/`, `sim/` | Historical feed reconstruction and local exchange |
| `include/pulsebook/wire/`, `dpdk/`, `bench/` | Custom protocol, transport helpers and measurement utilities |
| `apps/` | Replay, exchange demo, packet scenarios, latency engines and peers |
| `tests/` | Correctness tests |
| `scripts/benchmark.sh` | Build/test/latency runner |
| `scripts/level3/` | Manual veth setup and diagnostics |
| `results/2026-12-18/` | Retained current benchmark evidence |
| `results/level3/` | Earlier benchmark evidence |
| `results/local/` | Ignored logs from routine local experiments |

The [project review](docs/PROJECT_REVIEW.md), [custom wire protocol](docs/level3/WIRE_PROTOCOL.md), [replay guide](docs/NASDAQ_REPLAY.md), [local exchange guide](docs/LOCAL_EXCHANGE.md) and [roadmap](upcoming_version.md) give implementation details and remaining work.

## Scope and next steps

Pulse Order currently handles one instrument per engine, fixed five-level strategy views and a local client lifecycle. The historical adapter reconstructs deeper price levels before selecting that view. The simulator shares finite visible liquidity across orders but refreshes it on changed snapshots; own orders do not alter the historical tape. It does not estimate historical passive queue position or model fees, auctions, halts, self-trade prevention, cash or P&L. Its internal reports are not an OUCH implementation.

Live Nasdaq market-data access and authenticated exchange/broker order entry need separate connectivity, protocol adapters and operational controls. Connecting an Ethernet cable does not supply that feed or establish kernel bypass. Physical NIC/VFIO validation, hardware timestamps, wire/round-trip measurement, sequence-gap recovery, paced burst queues, multi-instrument state and client order replacement remain future work. See the roadmap for the intended progression.

Licensed under [MIT](LICENSE).
