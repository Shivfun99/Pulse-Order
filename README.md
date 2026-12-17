# Pulse Order

![Stars](https://img.shields.io/github/stars/Shivfun99/Pulse-Order?style=for-the-badge)

Pulse Order (called **PulseBook** in the code) is a C++20 trading packet processor built around DPDK. It decodes a market-data frame, updates a five-level order book, checks a simple imbalance strategy and risk limits, and sends an order frame.

I built it to understand the cost of that processing path. The strategy is a repeatable benchmark workload: more bid liquidity triggers a BUY, more ask liquidity triggers a SELL, and a balanced book produces no order.

```text
62-byte Ethernet frame → decode → L2 book → strategy → risk → order encode → TX
```

The engine uses integer price ticks, fixed-size storage and a preallocated outbox. Packet processing runs on one core, with allocation from preallocated DPDK pools and no logging in the measured region.

## Build and test

You need Linux, a C++20 compiler, CMake 3.22+, pkg-config and DPDK with the Ring PMD. AF_PACKET benchmarks also need the AF_PACKET PMD, iproute2 and sudo. The original result logs used DPDK 25.11.0; the cleanup was checked with DPDK 25.11.3 and GCC 15.2.

On Ubuntu, install the build dependencies:

```bash
sudo apt update
sudo apt install build-essential cmake ninja-build pkg-config dpdk dpdk-dev libdpdk-dev iproute2
```

```bash
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build --parallel
ctest --test-dir build --output-on-failure
```

Tests cover wire encoding, malformed frames, engine outcomes and latency percentiles. A DPDK build also runs virtual NO_SIGNAL, BUY, SELL, RISK_REJECT and INVALID_FRAME scenarios. Assertions stay enabled in Release tests.

To test the core without DPDK:

```bash
cmake -S . -B build-core -DCMAKE_BUILD_TYPE=Release \
  -DPULSEBOOK_ENABLE_DPDK=OFF -DPULSEBOOK_BUILD_BENCHMARKS=OFF
cmake --build build-core --parallel
ctest --test-dir build-core --output-on-failure
```

## Run the latency suite

Run all implemented latency benchmarks on CPUs 0 and 2:

```bash
./scripts/benchmark.sh --all --cpus 0,2
```

The script builds Release binaries, runs correctness tests, measures each path sequentially and saves logs plus machine details under `results/local/`. AF_PACKET prompts for sudo to create a temporary `pb_peer` ↔ `pb_eng` pair, then removes it on exit. Run from your normal user account in a terminal. If those test interfaces already exist, remove them with `./scripts/level3/remove_veth_afpacket.sh` first.

For Ring PMD benchmarks without sudo:

```bash
./scripts/benchmark.sh --cpus 0,2
```

Omit `--cpus` to use the first CPU allowed by your environment. Each path has 100,000 warmup events and 1,000,000 measured events. Output includes mean, p50, p95, p99, p99.9, maximum latency and failure counts. See the [run guide](docs/BENCHMARKS.md) for individual commands and troubleshooting.

## What the measurements cover

| Benchmark | Start | End |
|---|---|---|
| Ring PMD baseline | Packet returned by RX | BUY order accepted by TX |
| Ring PMD NO_SIGNAL | Packet returned by RX | Engine returns no-order decision |
| Ring PMD BUY / SELL | Packet returned by RX | Corresponding order accepted by TX |
| AF_PACKET over veth | Packet returned by RX | BUY order accepted by TX |

These are synthetic application processing measurements. They exclude RX waiting, physical NIC ingress/egress, switch time and exchange round trips. AF_PACKET uses the Linux kernel; its generator sends one trigger and waits for the returned order before sending the next. This does not measure throughput or burst queueing.

## Historical results

These values come directly from the committed logs. Each row has one million measured events and zero reported failures. New runs depend on the machine, compiler and background load.

| Path | CPU | p50 | p99 | Raw log |
|---|---:|---:|---:|---|
| Ring PMD baseline | 0 | 97.489 ns | 502.804 ns | [log](results/level3/latency_cpu0.txt) |
| Ring PMD baseline | 2 | 182.292 ns | 565.572 ns | [log](results/level3/latency_cpu2.txt) |
| AF_PACKET BUY | 0 | 1.737 µs | 3.262 µs | [log](results/level3/afpacket_latency_cpu0.txt) |
| AF_PACKET BUY | 2 | 1.832 µs | 7.822 µs | [log](results/level3/afpacket_latency_cpu2.txt) |

The [full results](docs/level3/FINAL_RESULTS.md) include regime-specific percentiles. Historical logs remain unchanged; fresh runs go into the ignored `results/local/` directory.

## Find your way around

| Path | Contents |
|---|---|
| `include/pulsebook/` | Header-only book, engine, strategy, risk, wire format and DPDK helpers |
| `apps/` | Scenario validator, latency benchmarks and AF_PACKET peers |
| `tests/` | Correctness tests |
| `scripts/benchmark.sh` | Build, test and latency runner |
| `scripts/level3/` | Manual veth setup and DPDK diagnostics |
| `docs/` | Run guide, project review, protocol and measurement details |
| `results/level3/` | Original benchmark logs |

Read the [project review](docs/PROJECT_REVIEW.md) for design tradeoffs and remaining gaps, the [wire protocol](docs/level3/WIRE_PROTOCOL.md) for packet fields, and the [roadmap](upcoming_version.md) for future work.

## Scope

This version handles one instrument and a small synthetic L2 feed. It does not implement venue connectivity, sequence-gap recovery, a fill/cancel lifecycle or hardware timestamping. Risk position changes when an order is emitted; the benchmark acknowledgement only reduces the outstanding-order count. These choices keep the workload small, but a live trading system needs richer state handling.

Licensed under [MIT](LICENSE).
