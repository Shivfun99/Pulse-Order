# Verified benchmark results — release consolidation

Measurements span 19–20 December 2026 and several workloads. These tables are selected observations, not one configuration. Source JSON/CSV files and executable identities accompany the compact [final optimization publication](../../results/production/2026-12-20/optimization). The full causal investigation and unchanged 79/100 readiness rubric remain in the [improvement report](../IMPROVEMENT_REPORT.md).

## CPU and book scopes

| Scope / configuration | Samples / retained | p50 | p99 | Source |
|---|---:|---:|---:|---|
| AAPL book mutation | 1,502,179 / 131,072 | 160 ns | 1,703 ns | historical/aapl_instrumented/latency.csv |
| Full-market book mutation | See source; first 131,072 retained | 360 ns | 1,473 ns | historical/market_instrumented/latency.csv |
| Matching, selected async burst | 1,000 / 1,000 | 100 ns | 371 ns | selected_async_run/latency.csv |
| Native memory order-ready | 1,000 / 1,000 | 1.533 µs | 3.377 µs | after/memory/latency.csv |
| Native memory first-leg fill | 1,000 / 1,000 | 2.915 µs | 5.300 µs | after/memory/latency.csv |

The book tails include p99.9/p99.99 from retained distributions: AAPL 6.362/17.933 µs and full-market 2.876/10.049 µs. These are first-retained historical samples, not whole-day uniform sampling. The 1,000-tick CPU runs do not support those deeper quantiles. Matching/accounting medians cannot be added to infer tick latency.

![Native components](../assets/performance/native_components.svg)
![Book timing](../assets/performance/order_book.svg)
![Native fill distribution](../assets/performance/native_fill_cdf.svg)

The final cleanup regression used three alternating paired memory runs. Both byte-identical versions measured 6.121 µs median-of-run-medians; median run p99 was 11.130 / 11.101 µs. These later observations are slower than the earlier baseline above and are retained explicitly. No cleanup runtime change or causal hardware explanation is inferred. [Regression data](../../results/production/2026-12-20/release/regression.json)

## Persistence and before/after

| Configuration | Service p50 | Service p99 |
|---|---:|---:|
| Strict before, 1,000 unpaced ticks | 2.875 ms | 8.258 ms |
| Strict after, same workload | 1.970 ms | 6.126 ms |
| Group before, owner 64, writer 64 | 28.752 ms | 88.904 ms |
| Group after, unchanged batches | 26.635 ms | 35.272 ms |
| Selected group owner 4 / writer 64, repeat 1 | 2.957 ms | 8.363 ms |
| Selected group owner 4 / writer 64, repeat 2 | 3.065 ms | 11.469 ms |
| Async at 64 ticks/s, confirmation 2 | 1.075 ms | 5.090 ms |

All rows have 1,000 ticks. Strict/group require durable publication; async does not require execution sync at publication. Separate sequential runs remain sensitive to storage/scheduling. Selected-group throughput was 587–658 completed hedged ticks/s in unpaced repeats; it did not reach the 1,000-ticks/s stretch target. The unchanged-batch group comparison is kept separate from the tuned configuration.

![Execution persistence](../assets/performance/durable_execution.svg)
![Strict before and after](../assets/performance/before_after_strict.svg)
![Group before and after](../assets/performance/before_after_group.svg)

## Finite paced operating envelope

| Mode | Offered ticks/s | Achieved ticks/s, repeats | Arrival-to-fill p99, repeats | Remaining queue |
|---|---:|---:|---:|---:|
| Memory | 1,000 | 999.982 / 999.960 | 0.144467 / 0.143191 ms | 0 / 0 |
| Strict | 16 | 16.015 / 16.014 | 23.873 / 21.266 ms | 0 / 0 |
| Group | 16 | 16.015 / 16.015 | 18.547 / 9.610 ms | 0 / 0 |
| Async | 64 | 64.038 / 64.052 | 4.428 / 5.723 ms | 0 / 0 |

Each pair met the documented acceptance checks with ≥1,000 ticks/run and zero rejection. These are not maximum sustainable capacities. The strict/group queue-p99 stretch target was missed. Failed higher-rate runs remain in local evidence. At async 96 ticks/s, a freshness/authority gate stopped a partially executed hedge; recovery retained its +10 position and remained disarmed, without resending an unrouted order.

![Rate and latency](../assets/performance/throughput_latency.svg)
![Queue-inclusive p99](../assets/performance/queue_inclusive.svg)

## Historical throughput and local failover

The three full-market throughput runs processed 268,744,780 records each in 184.160, 188.030 and 190.484 seconds: 1.459, 1.429 and 1.411 million records/s. The median is 1.429M. Independent reference verification at EOF is a separate 1,127.384-second run covering 8,906 instruments, 263,241,937 book events and 264 reference comparisons. Neither is durable order throughput.

Historical Python-reference failover totaled 20.577, 17.755 and 19.052 ms in three local shared-storage trials. Prior timeout had already suspected failure; takeover remained gated with one unresolved order and zero automatic resubmissions. This is not network failure detection or multi-host failover.

![Historical throughput](../assets/performance/historical_throughput.svg)
![Historical local failover](../assets/performance/local_failover.svg)

## Final integrated native soak

Exactly one final 900-second run completed in **900.229655531 s**, strict mode, 4 ticks/s, owner 1 / writer 64, preallocation, follower and snapshots. It delivered 3,601/3,601 ticks, 7,202 orders/fills, zero rejected inputs, zero final backlog and queue high water 1. Durable journal accepted/written/synced counts all ended at 36,074 records.

| Metric | Verified result |
|---|---:|
| Service p50 / p95 / p99 | 4.864182 / 6.827318 / 12.791515 ms |
| Scheduled-arrival-to-fill p50 / p95 / p99 | 4.971786 / 6.999140 / 12.887842 ms |
| Arrival-to-fill maximum | 155.919754 ms |
| Native peak RSS | 94,924 KiB = 92.70 MiB |
| Python + child summed peak RSS | 117,824 KiB = 115.06 MiB |
| Native CPU time | 874.210 s, ~97.11% of one core |
| WAL growth during run | 3,460,992 bytes / 36,052 records |
| Background snapshots / kill-reconcile-rearm checks | 14 / 14 |
| Independent reference checks | 90 |
| Final account | position 0, cash −72,020, cost 0, realized −72,020 ticks |

The follower caught up; no duplicate/accounting violations were reported. Final snapshot recovery in a fresh directory reproduced executions, account values, book and cursor exactly and stayed disarmed at epoch 2. The in-run kill/rearm checks exercise controls; separate 24-boundary SIGKILL tests establish process-crash recovery coverage. No physical power interruption was tested.

![Memory](../assets/performance/memory.svg)
![Final soak delivery](../assets/performance/soak_stability.svg)

## Evidence map and chart reproduction

- Current CPU/persistence/load/soak: [compact publication](../../results/production/2026-12-20/optimization/evidence_sources.json), local originals under `results/local/optimization_final_20261220/`.
- Historical book/throughput: [preserved historical directory](../../results/production/2026-12-19/final/evidence/historical).
- Independent full-file correctness: [counts](../../results/production/2026-12-20/optimization/historical_reference.json).
- Original local takeover: [measurements](../../results/production/2026-12-19/final/failover_results.json).
- Networking: [extracted source evidence](../../results/production/2026-12-20/release/network_evidence.json); [boundaries](../architecture/NETWORKING.md).
- Release checks, fresh-build identities and short regression: [release verification](../../results/production/2026-12-20/release/verification.json).
- Plot data, GNUplot scripts and input SHA256s: [chart manifest](../assets/performance/manifest.json).

```bash
# Requires GNUplot; reads preserved evidence, does not benchmark or start a soak.
python3 -B scripts/release_charts.py
# Re-render an individual chart directly from its committed TSV:
cd docs/assets/performance
gnuplot native_components.gnuplot
```

All 12 plots are SVGs, with explicit units, scopes and source sample counts. The memory and stability charts show sampled resources/windows, not a time series of per-tick latency. No extra soak was run to generate charts. See [methodology](../PERFORMANCE_METHODOLOGY.md) for limitations and [repository audit](../maintenance/REPOSITORY_AUDIT.md) for final regression details.

## Final fresh-build smoke and readiness

The primary four-mode command passed 1,000 ticks per mode with zero rejections. Later measured service p50/p99: memory **6.322/10.921 µs**, strict **2.747/11.823 ms**, group owner 64 **23.198/37.098 ms**, async owner 64 **9.184/12.669 ms**. These are retained alongside earlier selected baselines, rather than replacing different batching configurations or hiding a slower later observation. [Exact fresh-mode results](../../results/production/2026-12-20/release/four_modes.json)

| Area | Current status / boundary |
|---|---|
| Native execution | Verified local ITCH-to-simulated-fill owner; no live route |
| Historical market data | Full-file independent reference verified; displayed liquidity |
| OMS / risk / accounting | Native/reference/differential checks passed; bounded capacities |
| Journaling | Strict/group durability and weaker async publication tested |
| Snapshot recovery | Validated prefix restore; final soak state matched on a copy |
| Fault tolerance | Local crashes/corruption/quota/fencing tested; physical power loss untested |
| Protocol conformance | ITCH implemented; external order/transport subsets, not certified |
| AF_XDP | Historical generic/copy packet engine verified; separate financial integration |
| DPDK | Virtual-ring runtime verified, six apps compile; native NIC blocked |
| Hardware timestamps / wire | Not verified / not measured |
| Multi-host HA | Not implemented or verified; local shared-storage fence only |
| Long-duration stability | Final 900-second native soak passed; no 24-hour proof |
| Independent security review | Not performed; dependency inventory is not a vulnerability scan |
| Exchange certification / live deployment | Not obtained / not approved |
| Readiness rubric | Unchanged original 79/100; repository engineering checklist only |

Pulse-Order is a production-oriented trading simulation and systems engineering project. It is not independently certified or approved for live exchange deployment.
