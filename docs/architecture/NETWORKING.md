# AF_XDP networking: implemented path and limits

The verified setup is **generic XDP (`XDP_SKB`) with packet copies (`XDP_COPY`)** on the Linux `r8169` driver. The driver and kernel RX path remain involved. Calling this direct NIC DMA kernel bypass or verified zero-copy would be incorrect. It redirects selected packets to AF_XDP rather than delivering them through an ordinary application UDP/TCP socket.

## Packet and ownership path

```mermaid
flowchart LR
  NIC[Realtek Ethernet NIC] --> DRV[Linux r8169 driver]
  DRV --> SKB[Kernel skb receive path]
  SKB --> XDP[Generic selective XDP filter]
  XDP -->|normal traffic: PASS| STACK[Linux network stack]
  XDP -->|tagged probes: REDIRECT and copy| UMEM[Userspace UMEM frames]
  UMEM --> RX[AF_XDP RX descriptors]
  RX --> APP[Packet validation and ItchPacketEngine]
  APP --> ITCH[ITCH book, strategy, risk and 48-byte encoding]
  ITCH --> TX[AF_XDP TX descriptor submission]
  TX --> KTX[Kernel and driver transmit path]
  KTX --> NIC
  FREE[Free frame addresses] --> FILL[Fill ring]
  FILL --> UMEM
  KTX --> COMP[Completion ring: reusable frame addresses]
  COMP --> FREE
```

[XDP](https://docs.kernel.org/networking/af_xdp.html) runs a BPF packet action at a driver/native hook or the generic kernel path. AF_XDP maps bounded descriptor rings between kernel and userspace. UMEM is a registered memory area. The fill ring transfers available frame addresses to receive ownership; RX descriptors transfer received frames to the application. The application submits TX descriptors and reclaims frame addresses from the completion ring. Completion is an ownership signal, not a hardware wire timestamp or proof of remote receipt.

This application's UMEM has **256 frames × 4,096 bytes (1 MiB)**, 256-entry RX/TX and fill/completion rings, queue **0**, and receive batches up to **32**. Addresses and lengths are checked before access. A bounded free-frame queue tracks recycling. The application polls the socket and processes packets in one owner context. The orchestrator can pin receiver and peer to separate logical CPUs; the recorded engine run used CPU 0 and peer CPU 1. These are software affinities, not NIC hardware timestamping.

The filter matches explicit test MAC/tag/nonce criteria and passes unrelated traffic. The probe checks attachment ownership and detaches only its own program. This is a bounded engineering test, not a general authenticated market-data gateway. Current code explicitly selects SKB/copy and rejects a zero-copy socket result. Native XDP and zero-copy are distinct options in Linux; neither was verified here.

## Integration boundary

`ItchPacketEngine` receives historical ITCH records, reconstructs the book and invokes the existing strategy/risk/order encoding path. Bootstrap records establish state before timed events. Returned order payloads are validated. It does **not** invoke the new `NativeExecutionEngine` financial owner, durable execution WAL, accounting or local venue fills. DPDK has a separate path described in [DPDK.md](DPDK.md).

## Verified measurements

Source: `results/local/afxdp_20261219_110404_78285/summary.json`, `afxdp.json` in that same directory. These ignored local files exist on the measured machine; compact extracted values and source hashes are in the [release evidence](../../results/production/2026-12-20/release/network_evidence.json).

| Scope | Samples | p50 | p99 |
|---|---:|---:|---:|
| RX descriptor → order-response TX submission | 84 order outcomes | 3.807 µs | 9.108 µs |
| RX descriptor → response TX submission, mixed outcomes | 900 | 2.805 µs | 9.879 µs |
| Generic XDP timestamp → userspace | 900 | 301.536 µs | 893.468 µs |
| Peer software send/receive RTT through Wi-Fi/router/Ethernet | 900 | 1.991309 ms | 3.502817 ms |

The run verified 1,000 ITCH records and 88 encoded orders; sequence numbers 0–99 were warmup. A p99 from 84 orders is shown as the observed tail order statistic, **not** a credible p99 estimate under the repository's ≥1,000-sample policy. It is retained to report the original output transparently. Mixed outcomes have only 900 samples as well. No p99.9/p99.99 claim is supported. All timing includes timer overhead.

Descriptor timing excludes kernel RX, polling/queue wait, TX kick/completion and the wire. Generic-XDP-to-userspace timing includes kernel-to-application delivery and scheduling, not NIC arrival. RTT includes both processes, scheduling and the Wi-Fi/router/Ethernet route; do not halve it to claim one-way latency. NIC clock synchronization and hardware timestamps were not available.

## Hardware and operation

The recorded interface is `enp2s0`, Realtek RTL8168H / Linux `r8169`, linked at 1 Gbit/s. `wlp3s0` is the peer path through the router. Recorded native-XDP features were absent; timestamp reporting exposed software support and no PHC. Protected VFIO attachment is blocked by a firmware identity-mapping reservation. This does not justify disabling IOMMU or DMA protection.

Read-only checks and optional build commands are in the README. Privileged `--run` attaches a selective filter and sends packets; use the existing [AF_XDP probe guide](../AF_XDP_PROBE.md) for preconditions, bounded runs, teardown and historical-data commands. No networking configuration was changed during final release preparation.

Sources: [AF_XDP app](../../apps/pulsebook_afxdp_probe.cpp), [filter](../../bpf/pulsebook_probe.bpf.c), [packet engine](../../include/pulsebook/replay/trading_pipeline.hpp), [guarded runner](../../scripts/afxdp_probe.py), [Linux AF_XDP documentation](https://docs.kernel.org/networking/af_xdp.html).
