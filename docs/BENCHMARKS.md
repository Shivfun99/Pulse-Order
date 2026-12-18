# Running benchmarks

Run these commands from the repository root in a normal Linux terminal.

For the historical Nasdaq file, use the separate [ITCH replay tool](NASDAQ_REPLAY.md). The suite below continues to measure synthetic DPDK workloads.

## Full suite

```bash
./scripts/benchmark.sh --all --cpus 0,2
```

This builds a Release configuration, runs correctness tests, then runs:

1. Ring PMD BUY baseline.
2. Ring PMD NO_SIGNAL, BUY and SELL regimes.
3. AF_PACKET BUY over a temporary veth pair, with a raw-socket peer validating every returned order.

Runs are sequential for each requested engine CPU. Use `--afpacket` to select only AF_PACKET, or omit both switches for Ring PMD only. Each distribution contains one million measured events after 100,000 warmup events. Risk-rejected and malformed-frame paths are correctness scenarios, not separate latency distributions.

```bash
./scripts/benchmark.sh --help
./scripts/benchmark.sh --cpus 2 --output-dir results/local/my-run
```

The default log directory is `results/local/<timestamp>_<pid>/`. It contains test output, CPU/OS/compiler/DPDK details, Ring PMD results and separate AF_PACKET engine/generator logs. Failed commands return a nonzero status; their available logs remain in the output directory. Logs report raw timing distributions in nanoseconds, including timer overhead; no overhead is subtracted.

AF_PACKET needs sudo authentication, `iproute2` and `librte_net_af_packet.so`. The runner creates only its private test pair and removes it on normal exit or a handled signal. If an earlier interrupted run left the pair behind, remove it explicitly before retrying:

```bash
./scripts/level3/remove_veth_afpacket.sh
```

## Individual Ring PMD commands

```bash
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build --parallel
ctest --test-dir build --output-on-failure

./build/pulsebook_dpdk_latency_benchmark -l 0 \
  --no-pci --no-huge --in-memory --no-telemetry \
  --mbuf-pool-ops-name=ring_mp_mc --file-prefix=pb_latency

./build/pulsebook_dpdk_regime_benchmark -l 0 \
  --no-pci --no-huge --in-memory --no-telemetry \
  --mbuf-pool-ops-name=ring_mp_mc --file-prefix=pb_regime
```

Use an allowed CPU in place of `0`; `taskset -pc $$` shows the current CPU set. For manual CTest runs, configure `-DPULSEBOOK_TEST_CPU=2` if CPU 0 is unavailable. The suite runner sets this to the first requested CPU automatically.

## Manual AF_PACKET runs

Create the private pair:

```bash
./scripts/level3/setup_veth_afpacket.sh
```

Terminal 1:

```bash
DPDK_LIBDIR=$(pkg-config --variable=libdir libdpdk)
AF_PACKET_LIB=$(find "$DPDK_LIBDIR" -name librte_net_af_packet.so -print -quit)

sudo ./build/pulsebook_dpdk_afpacket_latency -l 0 \
  --no-pci --no-huge --in-memory --no-telemetry \
  --mbuf-pool-ops-name=ring_mp_mc -d "$AF_PACKET_LIB" \
  --vdev='eth_af_packet0,iface=pb_eng,qpairs=1,qdisc_bypass=1' \
  --file-prefix=pb_af_latency
```

After the engine prints `Waiting for benchmark generator...`, use terminal 2:

```bash
sudo ./build/pulsebook_afpacket_benchmark_generator pb_peer
```

The generator sends ten seed packets, then requests 100,000 warmup orders and one million measured orders. It validates each reply before sending another trigger. Both processes must finish with `Status: OK` and zero failures. The engine times processing internally; the generator does not report round-trip latency.

For a short functional check, replace the engine binary with `pulsebook_dpdk_afpacket_engine` and the generator with `pulsebook_afpacket_generator`. That pair sends eleven market packets and expects one BUY order. Remove the pair when finished:

```bash
./scripts/level3/remove_veth_afpacket.sh
```

## Interpreting results

- Compare distributions with the same workload and timing boundary. NO_SIGNAL ends before order encoding and TX, so it has a different scope from BUY/SELL.
- Ring PMD prints a separate timer-read overhead distribution. The AF_PACKET benchmark does not collect one.
- The recorder uses nearest-rank percentiles and converts TSC cycles with `rte_get_tsc_hz()`. Samples are preallocated before measurement; sorting happens afterward.
- Ring PMD checks the first and last returned order in each warmup/measured phase. AF_PACKET validates every returned order at the peer.
- AF_PACKET timing starts for each packet as it is processed in the received batch. It excludes RX polling and queue time before processing.
- The runner pins the DPDK engine to each selected CPU. The raw-socket generator is scheduled normally; document any additional affinity or OS tuning when comparing runs.
- Repeat runs on an otherwise quiet machine. CPU scheduling, frequency, compiler, DPDK version and thermal state can change the distribution. One run is not a latency guarantee.

The [Ring PMD method](level3/LATENCY_BENCHMARK.md) and [regime method](level3/REGIME_BENCHMARK.md) describe the workloads in more detail. [Historical results](level3/FINAL_RESULTS.md) link to the committed logs.

## Common failures

| Symptom | What to check |
|---|---|
| `libdpdk` not found | Install DPDK development packages; check `pkg-config --modversion libdpdk`. |
| Ring PMD library missing | Install the Ring PMD alongside DPDK. CMake searches DPDK's libdir and versioned PMD subdirectories. |
| CPU affinity error | Select a CPU allowed by `taskset -pc $$`. |
| DPDK runtime directory is unwritable | Run in a normal user session where DPDK can create its runtime files. |
| `sudo` requires a terminal | Run from an interactive terminal, authenticate with `sudo -v`, then retry. |
| AF_PACKET PMD not found | Install the AF_PACKET PMD for your DPDK installation. |
| `pb_peer` / `pb_eng` missing | Create the private pair before a manual run. |
| AF_PACKET peer times out | Check engine startup output, selected interface and PMD loading; restart both peers with fresh engine state. |

These software paths need neither hugepages nor VFIO device binding.
