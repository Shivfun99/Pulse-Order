<a name="top"></a>

<h1 align="center">Pulse-Order</h1>

<p align="center">
  Replay Nasdaq market data, simulate order execution, and measure the cost of durability in C++20.
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> &nbsp;·&nbsp;
  <a href="#architecture">Architecture</a> &nbsp;·&nbsp;
  <a href="#benchmarks">Benchmarks</a> &nbsp;·&nbsp;
  <a href="#networking">Networking</a> &nbsp;·&nbsp;
  <a href="#recovery">Recovery</a> &nbsp;·&nbsp;
  <a href="docs/README.md">Docs ↗</a>
</p>

<table>
  <tr>
    <td align="center" width="33%">
      <a href="#historical-replay"><strong>268,744,780 records</strong></a><br>
      Offline Nasdaq ITCH replay<br>
      <sub>8,906 symbols · 1.429M records/s</sub>
    </td>
    <td align="center" width="34%">
      <a href="#historical-replay"><strong>160 ns median</strong></a><br>
      Isolated AAPL L3 update<br>
      <sub>1.703 µs p99 · historical data</sub>
    </td>
    <td align="center" width="33%">
      <a href="#networking"><strong>3.807 µs median</strong></a><br>
      AF_XDP RX descriptor → TX submission<br>
      <sub>Generic/copy · 84 timed orders</sub>
    </td>
  </tr>
</table>

What happens between a market tick and a fill that survives a restart? Pulse-Order lets you trace the order through risk checks, matching, accounting and disk synchronization. You can run the simulator locally, replay historical L3 events, or inspect a Linux packet path. Each experiment has its own input and clock.

> [!NOTE]
> All orders and fills are simulated. The full-day recording ran offline. The AF_XDP experiment sent 1,000 AAPL records through a separate packet processor. Physical wire latency and live exchange execution remain unmeasured.

## Quick start

The core demo runs on Linux with CMake 3.22+, a C++20 compiler and Python 3. Once built, it runs offline without root privileges, a Nasdaq download or special NIC hardware.

<details>
<summary>Install build tools on Ubuntu or Debian</summary>

```bash
sudo apt-get update
sudo apt-get install build-essential cmake ninja-build python3 xxd git
```

The recorded build used GCC 15.2 and Python 3.14. The small ITCH example uses `xxd`.

</details>

```bash
git clone https://github.com/Shivfun99/Pulse-Order.git
cd Pulse-Order
cmake -S . -B build-release -DCMAKE_BUILD_TYPE=Release \
  -DPULSEBOOK_ENABLE_DPDK=OFF -DPULSEBOOK_ENABLE_AF_XDP=OFF \
  -DPULSEBOOK_HARDENING=ON
cmake --build build-release --parallel 2
ctest --test-dir build-release --output-on-failure
```

### Run your first 1,000 ticks

Run the following from the repository root. Each invocation creates a fresh parent directory so previous evidence stays intact.

```bash
mkdir -p results/local
run=$(mktemp -d results/local/pulse.XXXXXXXX)
./build-release/pulsebook_production_native --pipeline --mode memory \
  --count 1000 --output "$run/memory"
printf 'Results in %s\n' "$run/memory"
head -n 5 "$run/memory/latency.csv"
```

Open `native_execution.json` for the run summary. In `latency.csv`, compare `tick_to_fill_publication` with `scheduled_arrival_to_fill`. The second clock starts at the scheduled arrival, so it captures delays that the service timer misses.

<details>
<summary>Experiment 1 · Compare in-memory and strict execution in the same terminal</summary>

Run the first demo above to set `$run`. This second run adds durable storage, snapshots and a local follower. Use it to compare configurations. Several settings change together, so the difference cannot isolate the cost of a single sync.

```bash
./build-release/pulsebook_production_native --pipeline --mode strict \
  --count 1000 --snapshot --replica --output "$run/strict"

python3 - "$run" <<'PY'
import csv
import pathlib
import sys

print(f"{'Mode':<8} {'Interval':<32} {'p50 (µs)':>12} {'p99 (µs)':>12}")
for mode in ("memory", "strict"):
    path = pathlib.Path(sys.argv[1]) / mode / "latency.csv"
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            name = row["component"]
            if name in {"tick_to_fill_publication", "scheduled_arrival_to_fill"}:
                p50 = float(row["p50_ns"]) / 1000
                p99 = float(row["p99_ns"]) / 1000
                print(f"{mode:<8} {name:<32} {p50:>12,.3f} {p99:>12,.3f}")
PY
```

If service stays fast while scheduled-arrival latency grows, inspect `input_queue_wait` and the offered rate. To investigate disk stalls, inspect `fdatasync_batch` and the journal queue separately.

</details>

<details>
<summary>Experiment 2 · Decode a tiny synthetic ITCH feed and check the result against the reference</summary>

```bash
mkdir -p results/local
fixture=$(mktemp -d results/local/itch.XXXXXXXX)
xxd -r -p tests/fixtures/itch_demo.hex > "$fixture/demo.bin"
./build-release/pulsebook_historical_benchmark \
  --dataset "$fixture/demo.bin" --output "$fixture/check" \
  --full-market --verify --warmup 0
```

Inspect the [fixture bytes](tests/fixtures/itch_demo.hex) alongside the [field-by-field ITCH guide](docs/protocols/ITCH.md). The fixture exercises the historical decoder and reference checker without a full-day download.

</details>

## Architecture

The historical reader reconstructs displayed liquidity from a recording. The native simulator generates its own ITCH inputs and routes orders to a local price-time matching engine. The networking applications exercise packet handling separately.

```mermaid
flowchart TD
    H["Historical ITCH file"] --> B["L3 reconstruction"]
    B --> V["Strategy view and reference checks"]
    P["Synthetic A/B feeds"] --> Q["Bounded input queue"]
    Q --> F["Sequence checks and L3 updates"]
    F --> R["Strategy, risk and OMS"]
    R --> M["Simulated venue"]
    M --> A["Deduplicate fills and update accounts"]
    A --> U["Publish first fill"]
    R -. "Intent" .-> J["Journal writer"]
    A -. "Execution" .-> J
    J --> S["Snapshot and local follower"]
    classDef input fill:#16304a,stroke:#5985aa,color:#ffffff
    classDef output fill:#10574e,stroke:#3d9986,color:#ffffff
    class H,P input
    class V,U,S output
```

One C++ thread owns the trading state. The producer delivers events through an 8,192-slot single-producer, single-consumer queue. A separate writer handles the 1,024-record journal queue. A required disk sync can stall the owner while new ticks continue to arrive. Python launches runs and checks independent models outside the per-order path.

[System design](docs/architecture/SYSTEM_DESIGN.md) · [Execution engine](include/pulsebook/production/execution_engine.hpp) · [Input queue](include/pulsebook/bench/spsc_queue.hpp) · [Journal](include/pulsebook/production/binary_journal.hpp)

<details>
<summary>Trace a strict-mode order from intent to publication</summary>

```mermaid
sequenceDiagram
    participant E as C++ owner
    participant J as Journal writer
    participant V as Local venue
    participant C as Consumer
    E->>E: Reserve risk and create order intent
    E->>J: Append intent
    J-->>E: Intent durable
    E->>V: Route simulated order
    V-->>E: Execution report
    E->>E: Check execution ID and update accounts
    E->>J: Append execution records
    J-->>E: Execution durable
    E-->>C: Publish fill
```

The simulated venue supports partial fills, cancellations and replacements. Replacement loses time priority. Buy and sell reservations cover outstanding exposure until the order lifecycle permits release. Integer arithmetic tracks cash, cost and PnL.

[Order lifecycle](docs/ORDER_LIFECYCLE.md) · [Risk controls](docs/RISK_MANAGEMENT.md) · [All four persistence paths](docs/NATIVE_EXECUTION.md)

</details>

## Benchmarks

The results below come from separate runs on 19–20 December 2026. Timed intervals include instrumentation overhead. The [benchmark report](docs/performance/BENCHMARK_RESULTS.md) links the configurations, sample counts and 12 charts.

### Historical replay

The recording is consistent with the Nasdaq TotalView-ITCH 5.0 session of 30 December 2019. Its 8,251,407,909 decompressed bytes contain 268,744,780 records across 8,906 symbols.

| Isolated L3 mutation | p50 | p99 |
|:--|--:|--:|
| AAPL | 160 ns | 1.703 µs |
| Full market | 360 ns | 1.473 µs |

The AAPL distribution uses the first 131,072 retained timings. Three full-file throughput runs took 184.16–190.48 seconds, with a median of 188.03 seconds. A separate run with independent reference checks took 1,127.38 seconds.

<details>
<summary>Reproduce the full-day reference check</summary>

Follow the [dataset and checksum guide](docs/protocols/ITCH.md) to prepare `Data/nasdaq_full.bin`. The full check reads through EOF and takes considerably longer than the fixture.

```bash
./build-release/pulsebook_itch_replay --file Data/nasdaq_full.bin --symbol AAPL
mkdir -p results/local
replay=$(mktemp -d results/local/replay.XXXXXXXX)
./build-release/pulsebook_historical_benchmark --dataset Data/nasdaq_full.bin \
  --output "$replay/reference" --full-market --verify --no-instrumentation
```

The decoder resolves stock locates, indexes individual order references and maintains ordered price levels with FIFO links. L3 reconstruction covers displayed orders. Hidden liquidity and the fill probability of a hypothetical order remain unknown.

[Implementation](docs/architecture/ORDER_BOOK.md) · [Replay CLI](docs/NASDAQ_REPLAY.md) · [Throughput run](results/production/2026-12-19/final/evidence/historical/market_throughput_1/counts.json)

</details>

### Simulated execution

A hedged tick generates two simulated orders. Service time starts when the engine takes the tick and ends when it publishes the first leg’s fill. Throughput counts completed two-leg ticks. Input queueing and networking fall outside the service timer.

| Service time | p50 | p99 | Selected run |
|:--|--:|--:|:--|
| Memory | 2.915 µs | 5.300 µs | 1,000 unpaced ticks |
| Strict | 1.970 ms | 6.126 ms | 1,000 unpaced ticks, owner batch 1 |
| Group commit | 3.065 ms | 11.469 ms | Worse of two repeats, owner 4 / writer 64 |
| Async execution | 1.075 ms | 5.090 ms | Paced at 64 ticks/s, second confirmation |

Matching alone measured 100 ns p50 and 371 ns p99 in a separate 1,000-sample async burst. Different pacing and batch sizes limit comparisons across modes. A later fresh-build check measured 6.322 µs median in memory mode.

<details>
<summary>Compare the service distributions and fresh-build results</summary>

![Distribution of service time through first simulated fill publication](docs/assets/performance/native_fill_cdf.svg)

The later smoke test completed 1,000 ticks per mode with zero rejections. Group and async used owner batches of 64.

| Fresh build | p50 | p99 |
|:--|--:|--:|
| Memory | 6.322 µs | 10.921 µs |
| Strict | 2.747 ms | 11.823 ms |
| Group commit | 23.198 ms | 37.098 ms |
| Async execution | 9.184 ms | 12.669 ms |

In three paired memory runs, the soak executable and a byte-identical fresh build both recorded a median of run medians of 6.121 µs. Their median run p99 values were 11.130 and 11.101 µs. Run conditions matter even when the binaries match.

[Fresh-build data](results/production/2026-12-20/release/four_modes.json) · [Paired runs](results/production/2026-12-20/release/regression.json) · [Timing methodology](docs/PERFORMANCE_METHODOLOGY.md)

</details>

### Durability and queueing

The journal writer appends 96-byte binary records and uses `fdatasync` to advance a durable watermark. The measured workspace was on USB/ext4 storage. Waiting for the watermark took milliseconds, while in-memory execution took microseconds.

| Mode | Before routing | When can a fill be published? |
|:--|:--|:--|
| Memory | No persistence | Immediately after processing |
| Strict | Sync intent | After required execution records sync |
| Group | Sync intent | After the batch containing those records syncs |
| Async | Sync intent | Before execution sync, with possible loss on crash |

Starting the clock at the producer’s scheduled arrival captures the time spent waiting for the engine. Both paced repeats at each rate completed all offers and drained the queue. Maximum sustainable rates remain open.

| Mode | Hedged ticks/s | Scheduled arrival → first fill, p99 |
|:--|--:|--:|
| Memory | 1,000 | 0.143–0.144 ms |
| Strict | 16 | 21.27–23.87 ms |
| Group | 16 | 9.61–18.55 ms |
| Async | 64 | 4.43–5.72 ms |

<details>
<summary>Inspect the queueing chart and the failed 96 ticks/s overload run</summary>

![Queue-inclusive p99 at the confirmed operating rates](docs/assets/performance/queue_inclusive.svg)

At 96 ticks/s in async mode, one leg executed without its hedge. The engine halted. Recovery retained the +10 position and kept trading disarmed. The trial counts as a delivery failure. Strict and group also missed the 10 ms queue-inclusive p99 goal in at least one repeat.

[Optimization report](docs/IMPROVEMENT_REPORT.md) · [Durability design](docs/NATIVE_DURABILITY.md)

</details>

## Networking

The AF_XDP probe redirects selected Ethernet frames to userspace. Generic XDP keeps the Linux NIC driver, kernel receive path and packet copies involved. DPDK uses the original fixed L2 packet engine. Both paths run separately from the native durable simulator.

| Packet experiment | Result | Scope |
|:--|:--|:--|
| AF_XDP generic/copy | 3.807 µs p50 · 9.108 µs p99 | RX descriptor handling → order-response TX submission, 84 timed orders |
| Generic XDP delivery | 301.536 µs p50 | XDP → userspace |
| Software round trip | 1.991 ms p50 | Both processes, Wi-Fi, router and Ethernet, 900 timed responses |
| DPDK Ring PMD and AF_PACKET | Virtual and kernel-backed tests | Partial integration, native NIC probe blocked |

The probe carried 33,463 ITCH bytes in 1,000 AAPL records. It validated 88 order responses, of which 84 fell after warmup. The descriptor timer excludes kernel RX, prior waiting and the wire. The round trip cannot establish one-way latency.

<details>
<summary>Build optional networking targets and check hardware capabilities</summary>

```bash
sudo apt-get install pkg-config libxdp-dev libbpf-dev libdpdk-dev clang llvm
cmake -S . -B build-network -DCMAKE_BUILD_TYPE=Release \
  -DPULSEBOOK_ENABLE_DPDK=ON -DPULSEBOOK_ENABLE_AF_XDP=ON
cmake --build build-network --parallel 2
python3 -B scripts/network_capabilities.py
python3 -B scripts/afxdp_probe.py --build-dir build-network
```

For a virtual DPDK scenario, replace CPU 4 with an allowed logical CPU if needed.

```bash
./build-network/pulsebook_dpdk_scenarios -l 4 --no-pci --no-huge \
  --in-memory --mbuf-pool-ops-name=ring_mp_mc --file-prefix=pb_demo
```

The recorded ASUS TUF Gaming A15 FA506NCG used a Realtek NIC with the `r8169` driver. A firmware-required identity mapping blocked protected VFIO attachment. DMA and IOMMU protections stayed enabled. The probe explicitly selects copy mode. Native AF_XDP, zero-copy, direct DPDK NIC DMA and hardware timestamps remain unverified.

</details>

[Packet evidence](results/production/2026-12-20/release/network_evidence.json) · [AF_XDP guide](docs/AF_XDP_PROBE.md) · [Networking internals](docs/architecture/NETWORKING.md) · [DPDK support](docs/architecture/DPDK.md)

## Recovery

The strict-mode soak ran for **900.230 seconds at 4 ticks/s**. It completed **3,601 ticks and 7,202 fills** with zero rejected inputs and no final backlog. Restoring the snapshot in a new directory reproduced the accounts, execution history, L3 state and feed cursor. The leadership epoch advanced and trading stayed disarmed.

| Soak measurement | Result |
|:--|--:|
| Service time, p50 / p99 | 4.864 / 12.792 ms |
| Scheduled arrival to fill, p50 / p99 | 4.972 / 12.888 ms |
| Native peak memory | 92.70 MiB RSS |
| Background snapshots / kill, reconcile and rearm checks | 14 / 14 |
| Independent reference checks | 90 |

<details>
<summary>Review test coverage and recovery limits</summary>

- Release and Debug builds each passed 37 CTest checks. The 44-test production reference suite runs inside that count.
- The native configuration passed 36 applicable ASan/UBSan/LeakSan checks and six TSan checks.
- Tests covered 100,000 accounting operations, 24 process termination points, duplicate fills, feed gaps, risk gates, corruption, quota exhaustion and local fencing.
- Three earlier Python reference trials recorded local fenced takeover in 17.76–20.58 ms on shared storage. The follower mirror provides no multi-host quorum.

The 15-minute run demonstrates bounded stability. Process termination tests leave power-loss behavior unverified.

[Crash recovery](docs/CRASH_RECOVERY.md) · [Local failover](docs/HIGH_AVAILABILITY.md) · [Operations guide](docs/OPERATIONS_RUNBOOK.md)

</details>

<details>
<summary>Run the four modes, recovery checks or an optional 15-minute soak</summary>

Use `lscpu -e=CPU,CORE,SOCKET,ONLINE` to select allowed logical CPUs on separate physical cores. Replace 4 and 5 in the examples if needed. Run performance tests one at a time.

```bash
./scripts/production_validate.sh --profile durable-performance \
  --build-dir build-release --skip-build --cpu 4 --producer-cpu 5 \
  --integrated-samples 1000
ctest --test-dir build-release --output-on-failure \
  -R 'native_recovery|native_standby|binary_journal|journal_snapshot'
```

The following command starts a separate soak and writes new evidence.

```bash
./scripts/production_validate.sh --profile native-execution \
  --build-dir build-release --skip-build --cpu 4 --producer-cpu 5 \
  --sanitizers none --integrated-samples 1 \
  --native-soak-seconds 900 --native-soak-rate 4
```

</details>

## Limits and roadmap

The native simulator supports 64 instruments, 16 strategy indices and 256 OMS entries. The historical reader handles the separate 8,906-symbol workload and allocates nodes dynamically. Snapshots copy a validated journal prefix, so their size grows with the log.

V3 focuses on physical NIC integration, zero-copy networking, hardware timestamps and wire-to-wire measurements. Other open work includes journal rotation and compaction, internal NVMe benchmarks, protocol coverage and multi-host failover.

Pulse-Order has no live order routing or exchange certification. The [79/100 readiness checklist](docs/PRODUCTION_READINESS_AUDIT.md) tracks local engineering work. Independent security review and long-duration deployment validation remain open.

## Explore the repository

| Start here | What you’ll find |
|:--|:--|
| [C++ library](include/pulsebook/) · [Applications](apps/) | Market data, execution, risk, storage and benchmark entry points |
| [Packet filter](bpf/) · [Protocol support](docs/PROTOCOL_SUPPORT.md) | Linux packet selection and adapter coverage |
| [Tests](tests/) · [Reference models](scripts/production/) | Fixtures, fault injection and Python cross-checks |
| [Results](results/production/) · [Benchmark suite](docs/COMPLETE_BENCHMARKS.md) | Recorded evidence and reproduction commands |
| [Documentation index](docs/README.md) · [Repository audit](docs/maintenance/REPOSITORY_AUDIT.md) | Design guides, operating instructions and maintenance history |

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT license](LICENSE) · [Back to top ↑](#top)
