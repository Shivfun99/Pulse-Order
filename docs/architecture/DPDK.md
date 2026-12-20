# DPDK: partial integration, tested virtual path, blocked native NIC

**Classification: partially integrated packet-engine experiments.** Six DPDK applications compile with installed DPDK 25.11.3. Virtual-ring correctness scenarios passed during final release preparation. The native Realtek PMD probe compiles but has no successful hardware run. DPDK is not wired into the full durable native financial owner.

## What exists

| Target | Implemented path | Verification / limit |
|---|---|---|
| `pulsebook_dpdk_scenarios` | EAL → two Ring PMD ports → custom Ethernet frame → fixed L2 engine → encoded response | Fresh pass: 44 received frames, 43 valid, 1 rejected malformed, 1 buy, 1 sell, 1 risk rejection |
| `pulsebook_dpdk_latency_benchmark` | Ring PMD baseline and engine measurements | Compiles; earlier measured evidence retained in `results/` and `docs/level3/` |
| `pulsebook_dpdk_regime_benchmark` | Ring PMD strategy regimes | Compiles; historical scenario/latency evidence retained |
| `pulsebook_dpdk_afpacket_engine` | Kernel-backed AF_PACKET PMD engine | Compiles; earlier veth runs retained; not direct NIC DMA |
| `pulsebook_dpdk_afpacket_latency` | Kernel-backed AF_PACKET timing | Compiles; privileged veth setup is separate, not rerun here |
| `pulsebook_dpdk_nic_probe` | Native Realtek PMD tagged echo/probe | Compiles; VFIO/IOMMU attachment blocked, no measured NIC latency |

The header library and [CMake configuration](../../CMakeLists.txt) conditionally link `PkgConfig::DPDK`; `PULSEBOOK_ENABLE_DPDK` defaults ON, so core-only builds explicitly disable it. The Ring PMD dependency is linked where required. AF_XDP is a separate OFF-by-default option with libxdp/libbpf and a Clang BPF object.

## Actual virtual execution path

```mermaid
flowchart LR
  EAL[EAL initialization and lcore affinity] --> POOL[mbuf pool: 4095 buffers]
  GEN[In-process packet generator] --> TX0[rte_eth_tx_burst]
  TX0 --> R0[1024-slot single-producer single-consumer ring]
  R0 --> RX0[Engine rte_eth_rx_burst]
  RX0 --> PARSE[62-byte custom Ethernet frame validation]
  PARSE --> ENGINE[FixedL2TradingEngine]
  ENGINE --> ENC[Order response encoding]
  ENC --> TX1[rte_eth_tx_burst]
  TX1 --> R1[Return ring and generator validation]
  POOL --> GEN
  POOL --> RX0
```

`VirtualLink` creates two ports from rings, one RX/TX queue per port and 128 queue descriptors. Its mempool uses 4,095 mbufs, cache size zero and 2,048-byte data rooms. It uses DPDK RX/TX burst APIs, although many baseline operations request one packet. Failed TX and ownership cleanup are checked. The native NIC probe instead adjusts 256 RX/TX descriptors, uses a 4,095-mbuf pool with cache 128, bursts up to 32 and a bounded 20-second deadline. It checks the native `net_r8169` driver and tagged MAC/nonce frames. This is a hardware I/O probe, not trading-path or physical-wire timing.

## DPDK concepts versus project behavior

| Concept | Background | Project status |
|---|---|---|
| EAL | Initializes platform resources, lcores and PMDs | Implemented in every DPDK application |
| Poll-mode driver | Application polls RX queues rather than normal socket receive | Ring, AF_PACKET and native probe APIs implemented; physical native run blocked |
| Hugepages | Common DMA-friendly memory backing | Virtual test explicitly uses `--no-huge`; no release-preparation hugepage configuration |
| Mempool / mbuf | Bounded packet allocation and metadata | Implemented and released on success/failure paths |
| RX/TX queues / bursts | Queue-specific receive/transmit descriptors | Implemented as described above; hardware topology tuning unverified |
| CPU pinning | EAL lcores select execution CPUs | Implemented; choose allowed CPUs; no isolated-core claim |
| VFIO / IOMMU | Protected userspace device access and DMA translation | Probe tooling exists; firmware prevents protected attachment here |
| Durable owner integration | Packets would need validated feed → native owner handoff and measured queues | Future integration; absent from current DPDK path |

The [DPDK Ring PMD guide](https://doc.dpdk.org/guides-25.03/nics/pcap_ring.html) explains why virtual rings are useful without a physical NIC. [Linux VFIO documentation](https://docs.kernel.org/driver-api/vfio.html) describes IOMMU groups and protected device ownership. These concepts do not establish hardware verification for this project.

## Build and safe virtual test

```bash
cmake -S . -B build-network -DCMAKE_BUILD_TYPE=Release \
  -DPULSEBOOK_ENABLE_DPDK=ON -DPULSEBOOK_ENABLE_AF_XDP=OFF
cmake --build build-network --parallel 2
./build-network/pulsebook_dpdk_scenarios -l 4 --no-pci --no-huge \
  --in-memory --mbuf-pool-ops-name=ring_mp_mc --file-prefix=pb_virtual
```

Choose CPU 4 only if allowed. EAL needs access to its per-user runtime directory; a restrictive sandbox can block creation even for virtual rings. The command does not probe PCI or detach drivers. Installed 25.11.3 is verified; other distributions may package a different PMD set. No DPDK physical-wire result is published.

## Recorded hardware blocker

PCI `0000:02:00.0`, IOMMU group 15, requires firmware's non-relaxable identity region `0x95d33000–0x95d34fff`. Linux refuses protected VFIO attachment. Earlier restoration failed because a NetworkManager connection UUID no longer existed; the later read-only readiness guard detects the firmware restriction before driver changes. Linux `r8169` was restored and the link was up in the recorded check.

Do not disable IOMMU, DMA protection or reserved mappings. A compatible separate NIC/platform with a supported PMD, valid protected IOMMU group and independent management connection is needed for native hardware verification. Connecting an Ethernet cable alone cannot supply that support. See [hardware evidence and safeguards](../HARDWARE_BYPASS.md) and [hardware limits](../HARDWARE_LIMITATIONS.md).

Source map: [DPDK headers](../../include/pulsebook/dpdk), [scenario app](../../apps/pulsebook_dpdk_scenarios.cpp), [native probe](../../apps/pulsebook_dpdk_nic_probe.cpp), [read-only/guarded hardware runner](../../scripts/hardware_bypass_probe.py).
