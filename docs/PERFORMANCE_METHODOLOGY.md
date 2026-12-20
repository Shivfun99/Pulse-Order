# Benchmark methodology

This is the canonical measurement guide. [Current results and source index](performance/BENCHMARK_RESULTS.md) distinguish newer native financial runs from historical book/packet/reference results. There is no single project latency.

## Thirteen scopes

| Scope | Start → end | Exclusions / contract |
|---|---|---|
| 1. Isolated book mutation | Valid decoded event → order/level mutation complete | Decode, strategy, network and durable financial work excluded |
| 2. ITCH decode | Valid framed bytes → validated native event | File I/O and book mutation excluded |
| 3. Native order-ready | Dequeued native event service → order encoded/ready | Includes feed/book/strategy/risk/OMS and relevant WAL work; excludes later matching/accounting |
| 4. Matching | Simulated venue match invocation → reports | Does not represent live exchange matching |
| 5. Native simulated fill | Native service start → first-leg fill publication | Memory mode, no storage guarantee; second leg contributes to completed-tick throughput |
| 6. Strict durable fill | Same service start → required fill publication after sync | Intent before route and execution before publication barriers |
| 7. Group durable fill | Same → durable publication with owner/writer batching | Same required commit guarantee; collection/queue delay differs |
| 8. Async execution persistence | Same → fill publication | Intent durable before route; execution publication can precede sync |
| 9. Queue-inclusive response | Producer scheduled arrival → first-leg publication | Includes enqueue delay/backlog/service; paced open-loop records offered schedule |
| 10. AF_XDP userspace | RX descriptor handling → response TX descriptor submission | Excludes kernel RX, polling, queue wait, kick/completion and wire |
| 11. Network RTT | Peer software send → matching response receive | Both processes, software paths, router and Wi-Fi where used; not half-RTT one-way latency |
| 12. Historical throughput | Replay wall time with counts to EOF | Records/s, not orders/s; instrumented/reference and throughput runs separated |
| 13. Local failover | Recorded process failure wait → fenced gated takeover | Historical shared-storage reference; prior suspicion, no multi-host failure detector proof |

Intervals overlap. Never sum stage medians or add descriptor timing to an unrelated CPU benchmark. Tick-to-fill covers first-leg publication; a completed hedged tick includes two orders. The 8,906-symbol replay and bounded 64-instrument financial owner are distinct workloads.

## Quantiles and instrumentation

p50 is the median; p95/p99/p99.9/p99.99 are the values at or below which 95/99/99.9/99.99% of retained samples fall. Statistics use nearest-rank sorting. The native recorder caps retained distributions at 131,072 **first** samples, rather than reservoir sampling; total count/mean/max coverage can differ from retained percentile coverage. CSVs expose both `samples` and `retained`. Early-only distributions can miss later regime changes.

The publication policy requires ≥1,000 retained samples for p99, ≥10,000 for p99.9 and ≥100,000 for p99.99; those thresholds permit descriptive estimates, not strong tail-confidence claims. A 1,000-tick run cannot establish p99.9/p99.99. AF_XDP's historical 84-order/900-response p99 outputs are retained as observed order statistics and explicitly below this policy. Blank CSV percentiles mean unsupported, not zero.

`steady_clock` wall timing includes timer reads, descheduling, cache state and applicable waits. Timer overhead is measured independently and is not subtracted. Historical replay discards the first 10,000 selected book events by default; the AF_XDP run excludes sequences 0–99. The supplied native CSVs count their full 1,000 ticks; do not imply a shared warmup policy. Trace mode adds instrumentation and is compared only within a stated configuration.

Use Release builds, record compiler/version/flags and source/executable hashes, retain raw CSVs and counts, choose allowed CPUs on separate physical cores, and keep builds/other performance jobs out of timing runs. Pinning alone does not remove IRQs, sibling contention, thermal effects or scheduling. CMake applications explicitly use `-O3`; Debug tests remain useful for assertions/sanitizers. Linux hardening is enabled in the final audited builds.

## Offered load and queueing

Paced tests use open-loop scheduled arrivals. `rate` is offered hedged ticks/s; achieved throughput uses completed two-leg ticks divided by measured wall time. Queue-inclusive latency starts at scheduled arrival even if the producer/owner is delayed, reducing coordinated omission. Preserve offered/completed/rejected counts, offer-end backlog, queue high water, oldest age and drain time. Rate zero is a finite unpaced burst: it demonstrates neither a sustainable offered rate nor real network queue latency.

Two finite confirmations per mode require ≥1,000 samples and ≥10 seconds, zero rejection/loss, correct accounting, ≥98% offered throughput, bounded/non-growing backlog, maximum arrival-to-fill <500 ms and repeat p99 within 2× or 10 ms. Queue count budget is `max(4, 4*owner_batch, ceil(rate*0.5s))`. Financial risk/freshness gates are unchanged. Sampled windows and end backlog cannot rule out every possible transient. Successful confirmation is not a maximum-capacity proof or an unlimited-duration SLO.

| Mode | Confirmed offered ticks/s | Queue-inclusive p99 across repeats | 10 ms stretch objective |
|---|---:|---:|---|
| Memory | 1,000 | 0.143191–0.144467 ms | Met in these runs |
| Strict | 16 | 21.265932–23.873087 ms | Missed |
| Group | 16 | 9.610039–18.546550 ms | Missed in worse repeat |
| Async | 64 | 4.428033–5.723395 ms | Met in these runs |

The 150% async trial at 96 ticks/s failed the authority/feed gate after a partial hedge. It retained position +10 and recovery stayed disarmed. It is not silently omitted or labeled delivered. Other successful 150% tests do not prove saturation. [Final rate artifacts](../results/production/2026-12-20/optimization/operating_rates.json)

## Persistence and hardware

Memory is not durable. Strict/group require committed intent before routing and required execution records before publication. Async requires intent sync but can acknowledge execution before sync; its 10 ms periodic target is not a maximum data-loss bound. `fdatasync` duration is syscall wall time, not physical flash latency. Group owner batch and writer record batch differ.

The workspace uses USB ZEB-SD13/ext4 on `/dev/sda2`; the laptop's internal NVMe was not the measured storage. Four 1,000-pair storage trials show preallocated write+sync p50 behavior around 0.925–0.967 ms for sync alone, versus 2.159–2.251 ms on growing files. Storage outliers, allocation, filesystem state and scheduling remain. Sequential before/after runs cannot isolate causality as randomized interleaved trials would. Do not chase nanosecond durable-fill claims against measured millisecond sync costs.

The final integrated soak used strict mode, 4 ticks/s, owner batch 1, writer batch 64, 100 µs group window setting, preallocation, follower and snapshots for 900.230 seconds. Its 4.864 ms service median differs from a 1.970 ms unpaced strict run: workloads, pacing and cold/scheduled behavior differ. The 15-minute soak does not establish 24-hour reliability. CPU resource use (~97% of a core in the soak) includes busy polling; native RSS and summed Python+child RSS must be labeled separately.

## Reproduction and evidence

Use the README's tested core quick start and `production_validate.sh --profile durable-performance` for four modes. Use `benchmark_all.sh` for the historical suite, keeping its repeated EOF runs separate from short native checks. `optimization_sprint.py` preserves completed phases and guards its single final soak; it is a deliberate full sprint, not a quick latency command. Report generation reads evidence without running a soak.

[Final optimization report](IMPROVEMENT_REPORT.md) · [Native durability contracts](NATIVE_EXECUTION.md) · [Historical suite CLI](COMPLETE_BENCHMARKS.md) · [AF_XDP boundaries](architecture/NETWORKING.md)
