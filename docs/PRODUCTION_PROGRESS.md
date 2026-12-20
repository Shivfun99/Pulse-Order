> Final update, 20 December 2026: the native strict soak passed in 900.230 seconds, 3,601 ticks / 7,202 fills, zero rejects and zero final backlog. See [final evidence](IMPROVEMENT_REPORT.md). Earlier progress entries below are retained as history.

# Production engineering progress

Baseline: `9cf7b6068b4b6f71329fa34ed8028e8db193cbd4` plus the recorded initial
dirty working tree, branch `main`. Existing uncommitted work was preserved.
Initial state: `results/local/production_20261219_182631/baseline.json`.
Final compact evidence: `results/production/2026-12-19/final`.

| Phase | Completed evidence | Remaining limits |
|---|---|---|
| 1. Audit and baseline | Source/revision manifests, original evidence checked, fixed 100-point rubric | Independent external review absent |
| 2. Correctness and risk | Early fills/ACKs, replacement liability, atomic reservations, kill barrier, fixed-point accounting; 3,000-order cost/PnL reference | Complete strategy/session hierarchy, fees/FX/corrections and external review |
| 3. Protocol/feed recovery | ITCH 5.0, MoldUDP64 V1.00, Soup 3.00, OUCH 4.2 subset; bounded A/B dedup/gap/stale gates | Full OUCH operations and remote recovery services |
| 4. Persistence | FULL WAL commits, dedup/cursors, native FIFO checkpoints, associated recovery bundles, venue deterministic replay and lost-ACK recovery | Power removal and independent disk-loss authority untested |
| 5. Failover/overload | Verified mirror, shared-storage process fence, gated promotion, routing lease through native commit; quota/reorder/SPSC saturation tests | Multi-host consensus/partitions and complete mixed-production overload matrix |
| 6. Operations/security | Owner Unix controls/metrics, build hardening, presets, CI/static-analysis and deployment/monitoring examples | CVE scan, deployed service/collectors, independent security/compliance approval |
| 7. Profiling/performance | cProfile, native component cases, bounded terminal-state experiment, assembly/baseline studies retained | perf counters denied; no zero-allocation or institutional tail-SLO result |
| 8. Verification | 27 native / 40 production tests; 27 ASan/UBSan + 7 sanitized bridge tests, leak checks enabled; SPSC TSan; two 61-second native fuzz campaigns | Coverage-guided Python/SQLite fuzzing and host pressure campaigns absent |
| 9. Historical regression | Six EOF native runs: 268,744,780 records; 264 full-market reference checks; 3 throughput repeats; file SHA rechecked | Full Python safeguarded all-market replay not executed |
| 10. Final soaks/report | Final 900-second control and integrated soaks passed; JSON/CSV/charts/rubric/docs generated | 1h/6h/24h/72h not tested; strong latency tails remain |

Final-version control soak: 14,400/14,400 orders, no risk rejections or duplicate
accounting, 15 kill/snapshot injections, 900.193 seconds. Integrated soak:
3,601 ticks / 7,202 orders, 15 disconnect/reconcile/kill/checkpoint injections,
900.789 seconds, reference/position/cash checks passed. Its queue-inclusive p99
was 3.222 seconds. PASS means the recorded safety/delivery checks, not HFT latency.

Failures are preserved: two early 63.88/52.06-second control attempts stopped on
rate bursts. The first synchronous snapshot blocked admission; moving snapshots
to a separate WAL reader fixed that lock issue. The second failure showed
scheduling bursts needed explicit offered/rejected accounting. LeakSanitizer
could not run inside the ptrace sandbox; the approved outside-sandbox retry
passed with leak detection enabled. No failure was suppressed to obtain a pass.

Critical final review fixes: an in-flight route now holds authority until native
execution and venue commit finish, before ownership release; closed objects
cannot route. Native subprocess nonzero exits propagate, including sanitizer
errors. Malformed non-dictionary API inputs consistently reject.

Local checklist: 24/100 -> 79/100. Actual live production readiness remains
blocked. Next engineering work: full OUCH semantics, remote recovery and
reconciliation, full risk hierarchy, durable transcript rotation, multi-host
fencing, longer soaks, tail-latency work and independent reviews.

All work remains uncommitted on main. No live trades, branches, pushes, installed
services, BIOS/IOMMU weakening, driver changes or host network changes occurred.
