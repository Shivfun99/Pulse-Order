# Pulse-Order

Native C++20 trading simulation infrastructure: NASDAQ TotalView-ITCH market-by-order reconstruction, strategy execution, pre-trade risk, OMS, price-time matching, accounting, durable journaling and recovery. Linux networking experiments exercise AF_XDP and DPDK separately.

**Networking status: AF_XDP generic/copy — partial network-stack bypass.** Selected Ethernet frames are redirected to userspace instead of normal network-stack delivery. The Linux NIC driver, generic kernel receive path and packet copies remain involved. Direct NIC DMA through DPDK and AF_XDP zero-copy have not been verified.

| Verified experiment | Data processed | Measured result |
|---|---|---|
| AF_XDP Nasdaq packet engine | 1,000 AAPL ITCH records; 33,463 ITCH bytes; 88 encoded order responses | **3.807 µs p50** from RX descriptor handling to order-response TX submission, across 84 timed order responses |
| Full software network round trip | Same packet test; 900 timed responses after 100 warmup records | **1.991 ms p50** through Wi-Fi, router and Ethernet, including both software processes |
| Offline full-market replay | **268,744,780 records**, **8,906 symbols**, **8.25 GB** of decompressed ITCH data | **1.429 million records/s** median; **188.03 seconds** median across three full-file runs |

The full-day replay was offline; its 268.7 million records were not transmitted through AF_XDP. Descriptor-to-TX timing excludes kernel RX, queueing and the wire; **physical-wire latency has not been measured**. [Packet-test evidence](results/production/2026-12-20/release/network_evidence.json) · [Replay evidence](results/production/2026-12-19/final/evidence/historical/market_throughput_1/counts.json)

The project connects market-data correctness to order lifecycle and financial state, then measures CPU work, persistence and queueing independently. It is a production-oriented systems engineering project, **not independently certified or approved for live exchange deployment**. Historical feeds, simulated fills and experimental networking do not constitute live exchange connectivity.

[Quick start](#quick-start) · [Architecture](docs/architecture/SYSTEM_DESIGN.md) · [Results and charts](docs/performance/BENCHMARK_RESULTS.md) · [Documentation index](docs/README.md)

## Performance at a glance

These are different workloads and configurations, measured on 19–20 December 2026. A book update is not an order round trip. Values include instrumentation overhead where timed.

| Measurement boundary | p50 | p99 | Configuration / evidence |
|---|---:|---:|---|
| Isolated AAPL displayed-book mutation | 160 ns | 1.703 µs | Historical ITCH; first 131,072 timings retained |
| Isolated full-market book mutation | 360 ns | 1.473 µs | 8,906-symbol historical workload |
| Simulated matching only | 100 ns | 371 ns | Supplied async burst; 1,000 samples |
| Earlier native simulated tick → first-leg fill publication | 2.915 µs | 5.300 µs | Memory mode, unpaced 1,000 ticks |
| Strict durable tick → fill publication | 1.970 ms | 6.126 ms | Unpaced 1,000 ticks; owner batch 1 |
| Group durable tick → fill publication | 3.065 ms | 11.469 ms | Worse of two repeats; owner 4 / writer 64 |
| Async tick → fill publication | 1.075 ms | 5.090 ms | Paced 64 ticks/s, second confirmation; execution can precede sync |
| AF_XDP RX descriptor → order-response TX submission | 3.807 µs | 9.108 µs | Generic/copy; 84 timed orders, not wire latency |
| Local fenced takeover, historical Python reference | 17.76–20.58 ms total | — | Three process-crash trials; shared storage, not multi-host |

Full-market replay processed **268,744,780 records**, covering **8,906 symbols**, at a median **1.429 million records/s** across three uninstrumented runs (184.16–190.48 s). An independent full-file correctness run took 1,127.38 s; correctness instrumentation and throughput runs are separate.

![Native service distribution](docs/assets/performance/native_fill_cdf.svg)

The final short regression check measured 6.121 µs median-of-run-medians for both the soak binary and the byte-identical fresh build (three paired 1,000-tick memory runs); median run p99 was 11.130 / 11.101 µs. The later host conditions slowed both versions equally. [Regression evidence](results/production/2026-12-20/release/regression.json)

[Exact sources, sample counts, configuration and all 12 charts](docs/performance/BENCHMARK_RESULTS.md) · [Timing methodology](docs/PERFORMANCE_METHODOLOGY.md)

## Architecture

```mermaid
flowchart LR
  H[Historical BinaryFile ITCH] --> D[Decode and L3 reconstruction]
  D --> V[Five-level strategy view]
  P[Native paced simulation producer] --> Q[Bounded input queue]
  Q --> F[Native A/B feed arbitration and ITCH book]
  F --> S[Strategy and portfolio risk]
  S --> O[OMS intent and 48-byte encoding]
  O --> X[Price-time exchange simulator]
  X --> A[Execution identity and accounting]
  A --> U[Fill publication]
  O --> J[Binary WAL queue]
  A --> J
  J --> W[Writer and durable watermark]
  W -. Required commit barriers .-> X
  W -. Required commit barriers .-> U
  W --> B[Prefix snapshots and local standby]
  V --> S0[Historical strategy benchmark]
  C[Python orchestration and independent references] -. Launch and verify .-> P
  N[AF_XDP packet engine and DPDK experiments] -. Separate integration boundary .-> N0[Packet strategy / order responses]
```

The financial path has one C++ state owner. Python launches runs, gathers resources and checks independent models; it does not handle individual native orders. The AF_XDP application runs ITCH/book/strategy/risk/encoding, while the DPDK applications use the original fixed L2 packet engine. Neither is the complete durable financial pipeline shown above.

## Core capabilities

- **Market data:** validated ITCH 5.0 binary decoding, stock-locate resolution, displayed L3 order lifecycle and multi-symbol EOF replay. A/B arbitration buffers gaps, checks duplicate bytes and gates stale or incomplete feeds.
- **Book and venue:** per-order references, price levels and FIFO queues; a separate simulated venue matches price-time priority, partial fills, cancellation and replacement. Replacement loses time priority.
- **Financial state:** native OMS, independent buy/sell reservations, position/notional/exposure/rate/loss limits, epoch and kill gates, checked integer cash/cost/PnL and retained execution identities.
- **Persistence:** bounded binary WAL, strict and group commit barriers, asynchronous execution persistence, checksummed prefix snapshots, guarded replay and local fenced standby. Async execution publication has a weaker crash contract.
- **Verification:** independent book/matching/accounting models, malformed-input tests, feed faults, corruption/quota tests, real SIGKILL recovery, sanitizers and native fuzzing evidence.
- **Networking:** verified generic/copy AF_XDP packet processing; tested DPDK virtual rings and kernel-backed AF_PACKET implementations; experimental native NIC PMD probe.

## Quick start

Linux, CMake ≥3.22, a C++20 compiler and Python 3 are sufficient for the core. The audited environment used GCC 15.2 and Python 3.14. Optional dependencies are described below. Ubuntu/Debian dependency installation:

```bash
sudo apt-get update
sudo apt-get install build-essential cmake ninja-build python3 xxd
cmake -S . -B build-release -DCMAKE_BUILD_TYPE=Release \
  -DPULSEBOOK_ENABLE_DPDK=OFF -DPULSEBOOK_ENABLE_AF_XDP=OFF \
  -DPULSEBOOK_HARDENING=ON
cmake --build build-release --parallel 2
ctest --test-dir build-release --output-on-failure
```

Run the complete native simulation without the large dataset, sudo or network access. Use a new output directory for every run; inspect `native_execution.json` and `latency.csv`.

```bash
./build-release/pulsebook_production_native --pipeline --mode memory \
  --count 1000 --output results/local/demo-memory
./build-release/pulsebook_production_native --pipeline --mode strict \
  --count 1000 --snapshot --replica --output results/local/demo-strict
```

A tiny, clearly labeled synthetic ITCH fixture demonstrates the actual historical decoder and independent book checker:

```bash
xxd -r -p tests/fixtures/itch_demo.hex > /tmp/pulse-itch-demo.bin
./build-release/pulsebook_historical_benchmark \
  --dataset /tmp/pulse-itch-demo.bin --output results/local/demo-book \
  --full-market --verify --warmup 0
```

Build unoptimized Debug tests separately (benchmark applications explicitly request `-O3`):

```bash
cmake -S . -B build-debug -DCMAKE_BUILD_TYPE=Debug \
  -DPULSEBOOK_ENABLE_DPDK=OFF -DPULSEBOOK_ENABLE_AF_XDP=OFF
cmake --build build-debug --parallel 2
ctest --test-dir build-debug --output-on-failure
```

## Market data and L3 reconstruction

The local recording is consistent with **30 December 2019**, not the earlier October description. It contains 8,251,407,909 decompressed bytes. [Dataset provenance, official download commands and a decoded Add Order example](docs/protocols/ITCH.md) explain the framing, checksum and licensing boundary.

L1 provides best quotes, L2 aggregates price levels, and L3 identifies displayed individual orders. The historical book uses a locate-indexed symbol array, a global order-reference hash table, ordered price maps and reference-linked FIFO queues. It reconstructs displayed liquidity, not undisclosed exchange state or historical execution probability.

```bash
./build-release/pulsebook_itch_replay --file Data/nasdaq_full.bin --symbol AAPL
./build-release/pulsebook_historical_benchmark --dataset Data/nasdaq_full.bin \
  --output results/local/full-reference --full-market --verify --no-instrumentation
```

The second command is an expensive independent EOF check, unnecessary for the quick start. [Book internals](docs/architecture/ORDER_BOOK.md) · [Original replay CLI](docs/NASDAQ_REPLAY.md)

## Native execution and durability

A hedged benchmark tick submits two simulated orders. Published service timing ends at the first leg's fill; achieved throughput counts completed two-leg ticks. Feed decoding, book updates, strategy, risk, OMS and encoding precede routing. Matching, execution deduplication and accounting follow. Queue-inclusive timing begins at the producer's scheduled arrival.

| Mode | Before simulated routing | Execution publication | Crash guarantee |
|---|---|---|---|
| Memory | No sync | Immediate | No persistence |
| Strict | Intent durably committed | Required execution records synced | Recover validated committed log; reconcile before rearm |
| Group | Same intent barrier | Same durable requirement, batched | Same publication guarantee; extra collection/owner wait |
| Async | Intent still durably committed | May precede execution sync | Unsynced published executions can be lost |

The writer uses 96-byte records, a 1,024-record bounded queue, sequential writes, `fdatasync` and explicit completion watermarks. Group deadlines are bounded; preallocation uses 4 MiB KEEP_SIZE extents without changing logical EOF. Millisecond sync waits on the measured USB/ext4 volume dominate microsecond CPU processing. Neither process-crash tests nor successful sync establish physical power-loss certification.

[Four durability sequence diagrams, native ownership and recovery](docs/NATIVE_EXECUTION.md)

## Confirmed operating points

Two paced open-loop confirmations per mode retained scheduled arrivals, completed all offers without rejection, and drained their queues. These are **finite confirmed rates**, not established maximum sustainable capacities.

| Mode | Hedged ticks/s | Queue-inclusive p99, both repeats |
|---|---:|---:|
| Memory | 1,000 | 0.143–0.144 ms |
| Strict | 16 | 21.27–23.87 ms |
| Group | 16 | 9.61–18.55 ms |
| Async | 64 | 4.43–5.72 ms |

Strict/group miss the 10 ms queue-p99 stretch target. The async 96 ticks/s overload trial failed closed with one unmatched executed leg; recovery retained its +10 position and stayed disarmed. That failure is preserved, not counted as successful delivery.

![Queue-inclusive latency](docs/assets/performance/queue_inclusive.svg)

The final **900.230-second strict soak** at 4 ticks/s completed **3,601 ticks / 7,202 fills**, rejected zero inputs and ended with no backlog. Service p50/p99 was **4.864 / 12.792 ms**; scheduled-arrival-to-fill p50/p99 was **4.972 / 12.888 ms**. Native peak RSS was **92.70 MiB**. Fourteen background snapshots, fourteen kill/reconcile/rearm checks and ninety reference checks passed; the follower caught up. Fifteen minutes is bounded stability evidence.

## Networking: AF_XDP and DPDK

| Capability | Implementation status | Runtime verification |
|---|---|---|
| Historical binary replay | Implemented | Full dataset and independent reference |
| AF_XDP generic/copy | Implemented packet engine | Local Realtek hardware, historical ITCH payloads |
| AF_XDP native mode | Not selected by current probe | Not verified |
| AF_XDP zero-copy | Current probe explicitly requires copy | Not verified |
| DPDK | Partial integration: Ring/AF_PACKET packet engine and native NIC probe | Virtual-ring scenarios passed; native NIC blocked |
| NIC hardware timestamps | No verified implementation/path | No PHC in recorded setup; software timestamps only |
| Physical-wire latency | No measurement | Not measured |

Verified AF_XDP order-response timing is **3.807 µs p50**, from RX descriptor handling to TX submission. Generic XDP-to-userspace p50 was **301.536 µs**; the full Wi-Fi/router/Ethernet software RTT p50 was **1.991 ms**. These intervals have different boundaries. RTT cannot be divided by two to establish one-way latency.

Optional build (Ubuntu/Debian package names):

```bash
sudo apt-get install pkg-config libxdp-dev libbpf-dev libdpdk-dev clang llvm
cmake -S . -B build-network -DCMAKE_BUILD_TYPE=Release \
  -DPULSEBOOK_ENABLE_DPDK=ON -DPULSEBOOK_ENABLE_AF_XDP=ON
cmake --build build-network --parallel 2
# Select an allowed logical CPU; virtual rings do not access a physical NIC.
./build-network/pulsebook_dpdk_scenarios -l 4 --no-pci --no-huge \
  --in-memory --mbuf-pool-ops-name=ring_mp_mc --file-prefix=pb_demo
# Read-only capability checks, no attachment or driver binding:
python3 -B scripts/network_capabilities.py
python3 -B scripts/afxdp_probe.py --build-dir build-network
```

Privileged attachment and packet-send commands are kept in the [AF_XDP operating guide](docs/AF_XDP_PROBE.md). The Realtek NIC cannot be attached to protected VFIO in the recorded setup because firmware requires a non-relaxable identity IOMMU mapping. No IOMMU/DMA protections were disabled. [Networking internals](docs/architecture/NETWORKING.md) · [Exact DPDK status and commands](docs/architecture/DPDK.md)

## Reproducing benchmarks and recovery checks

Choose allowed CPUs on separate physical cores (`lscpu -e=CPU,CORE,SOCKET,ONLINE`). The following runs the four current native persistence modes; it does not repeat historical replay or a soak:

```bash
./scripts/production_validate.sh --profile durable-performance \
  --build-dir build-release --skip-build --cpu 4 --producer-cpu 5 \
  --integrated-samples 1000
ctest --test-dir build-release --output-on-failure -R 'native_recovery|native_standby|binary_journal|journal_snapshot'
```

To reproduce a 15-minute native soak in a **new** evidence directory, only when desired:

```bash
./scripts/production_validate.sh --profile native-execution \
  --build-dir build-release --skip-build --cpu 4 --producer-cpu 5 \
  --sanitizers none --integrated-samples 1 \
  --native-soak-seconds 900 --native-soak-rate 4
```

This release preparation completed exactly one final 900-second soak and did not rerun it. [Historical benchmark suite](docs/COMPLETE_BENCHMARKS.md) · [All 13 timing scopes](docs/PERFORMANCE_METHODOLOGY.md) · [Final optimization evidence](docs/IMPROVEMENT_REPORT.md)

The final fresh-build four-mode smoke completed 1,000 ticks per mode with zero rejections. Its service p50/p99 was memory **6.322/10.921 µs**, strict **2.747/11.823 ms**, group **23.198/37.098 ms** (owner batch 64), and async **9.184/12.669 ms** (owner batch 64). These later measurements differ from the selected optimization baselines above; the group/async smoke uses larger owner batches than the tuned/operating-point rows. [Fresh-run evidence](results/production/2026-12-20/release/four_modes.json)

## Correctness and recovery

Fresh Release and Debug builds each pass **37 CTest checks**, including the **44-test production-reference suite** (counts overlap). The final native configuration also passed 36 applicable ASan/UBSan/LeakSan checks and six TSan checks. Coverage includes independent financial/matching models, 100,000 accounting operations, 24 SIGKILL boundaries, feed/risk gates, duplicate fills, corruption, quota exhaustion and local fencing. Historical native fuzzing and full-file independent book evidence are retained.

Recovery of the final soak snapshot reproduced accounts, 7,202 executions, book state and feed cursor exactly in a new directory; epoch advanced and trading stayed disarmed. A mirror is not a durability quorum. Live exchange reconciliation, multi-host consensus and external certification remain absent.

## Repository and documentation

```text
include/pulsebook/   Header-only C++ book, execution, risk, storage and transport code
apps/               Executables and benchmark entry points
bpf/                Selective generic-XDP filter
scripts/production/ Python orchestration and independent reference models
scripts/            Build, benchmark, hardware checks and documentation tooling
tests/              C++, Python, fuzz entry points and small protocol fixtures
config/production/  Reference-service deployment/monitoring examples
docs/               Architecture, protocols, methods, results and operator guides
results/production/ Selected compact evidence; local runs are ignored
Data/               Local dataset, ignored by Git
```

Start with the [documentation index](docs/README.md). Current canonical documents supersede dated reports as operator guidance; historical evidence remains available. [Repository audit and cleanup record](docs/maintenance/REPOSITORY_AUDIT.md)

## Hardware requirements and limits

Core simulation needs Linux and ordinary RAM/storage; hardware networking requires a supported NIC/driver and privileges. The audited laptop is an ASUS TUF Gaming A15 FA506NCG, with a Realtek `r8169` Ethernet NIC. The measured workspace resides on USB ZEB-SD13/ext4, not its internal NVMe. CPU affinity, scheduling, thermal state and storage stalls affect tails.

The native financial owner currently bounds instruments to 64, strategies to 16 and OMS records to 256. The historical book supports the separate 8,906-symbol workload and still allocates nodes. Prefix snapshots grow with WAL length; there is no journal rotation/compaction. The verified AF_XDP and DPDK packet engines are not complete durable-native network gateways. Protocol adapters are subsets; there is no exchange certification, real order routing, independent security approval, verified multi-host HA or long-term production soak.

The repository-specific readiness checklist remains **79/100**, with its original weights. It is an engineering checklist, not a certification. [Readiness criteria](docs/PRODUCTION_READINESS_AUDIT.md)

## Roadmap, license and contributing

Priorities are supported native/zero-copy networking and hardware timestamp tests, complete external protocol/reconciliation semantics, WAL lifecycle management, measured internal-NVMe persistence, multi-host authority and longer operational validation. These are unverified future work.

The existing [MIT license](LICENSE) is unchanged. See [CONTRIBUTING.md](CONTRIBUTING.md) for build/test expectations and [SECURITY.md](SECURITY.md) for private security reporting guidance.
