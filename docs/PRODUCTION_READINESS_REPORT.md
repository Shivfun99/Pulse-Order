> Historical report: retain its original workload/date. Current native results and completed final soak are in [benchmark results](performance/BENCHMARK_RESULTS.md); use the [documentation index](README.md) for current guidance.

# Production readiness report — 19 December 2026

The original assessment below is preserved. The subsequent
[measured improvement report](IMPROVEMENT_REPORT.md) records repeated comparisons,
the contended soak failure, current validation and remaining migration work.
The kernels have since been connected in a [native local execution owner](NATIVE_EXECUTION.md).
Its current tests, measurements and remaining gates are recorded separately; this
original assessment is not a claim that the native owner is ready for deployment.

Pulse Order now includes a recoverable **local trading simulation** around its
existing native C++ engine. Initial verified checklist: **24/100**; final:
**79/100**, using the requested fixed category weights. This is a transparent
engineering checklist, not an independent audit or probability. Actual live
exchange deployment is blocked and not approved. Incomplete critical production
requirements prevent a production-ready designation regardless of score.

[Audit and point-by-point gaps](PRODUCTION_READINESS_AUDIT.md) ·
[Benchmark report](PRODUCTION_BENCHMARK_REPORT.md) ·
[Machine evidence](../results/production/2026-12-19/final/production_readiness.json) ·
[Gates](../results/production/2026-12-19/final/acceptance_gates.json)

## Delivered behavior

MoldUDP64 V1.00 framing and bounded A/B arbitration feed the native ITCH 5.0
decoder, full-depth book, independent reference and strategy. Local portfolio
risk reserves exposure atomically and commits intentions before routing.
OUCH 4.2/SoupBinTCP 3.00 bytes connect the gateway to the existing native
price-time simulator. Client and venue journals commit execution/report effects;
reconnect replays missing responses without blindly resending orders.

The ledger tracks cash, positions, signed cost, realized/unrealized PnL, cumulative
filled value and pending exposure. Controls cover quantity/value/position,
portfolio gross/net, strategy gross, outstanding/rate/loss/collar/self-trade and
market/session gates. Kill sets an admission barrier before waiting for locks,
records cancellation intent and tracks unresolved orders. Rearm is explicit.

Checksummed native book snapshots preserve FIFO priorities. Atomic recovery
bundles associate market book, feed cursor, client and venue snapshots. Restarts
stay gated. A bounded event-stream standby verifies a mirror and can reopen the
original shared-storage authority only after acquiring its process fence.
Private owner-authenticated Unix health/control/metrics endpoints, Release
hardening, presets, CI and monitoring/deployment examples are included.

## Defects corrected

Early-fill rejection/late-ACK handling; incorrect rejection of marketable limits
at full venue capacity; execution deduplication after terminal recycling;
pending replacement liability after full fill; replacement self-trade prices;
partial cancellation accounting; report-cursor atomicity; kill delayed by lock
wait; instrument isolation; quota rollback/gating; full reorder-window repair;
snapshot admission blocking; lost-response durable venue replay; shutdown ownership
release during in-flight routing; checked native subprocess exits; atomic
nonempty native/financial snapshot association. Regression tests cover each.

## Verification and failures

Final Release native checks: **27/27**; production Python checks: **40/40**.
ASan/UBSan native checks: **27/27**; sanitized bridge integration: **7/7**,
with LeakSan explicitly enabled. Native SPSC TSan passed. Clang static analysis
of the native bridge completed without diagnostics; broader independent static
and security review remain unperformed. Extended native libFuzzer: **625,289 inputs in
61 seconds**, with valid nonempty checkpoint and ITCH seeds.
An earlier decoder-focused campaign passed 1,855,158 inputs in 61 seconds.
Python mutation ran 60 seconds: 905,462 inputs each for Mold/Soup/OUCH, 13,718 each for snapshot and
configuration. This is mutation smoke, not coverage-guided Python/SQLite fuzzing.

Seven real isolated SIGKILL lifecycle boundaries passed. Snapshot/journal
corruption and actual SQLite capacity exhaustion fail closed. Concurrent risk,
duplicate fills, lost ACK replay, nonempty bundle restore and local fencing pass.
Three shared-disk takeovers preserve unresolved exposure and remain gated;
17.76–20.58 ms includes process termination and recovery after prior timeout.
These tests do not simulate a real multi-host network partition or power loss.

Two early soaks stopped after 63.88 and 52.06 seconds on admission-rate bursts.
They are retained as failures, not omitted. The first synchronous snapshot
blocked admission; asynchronous snapshots removed that lock issue, but the
second failure shows snapshots alone did not explain scheduling bursts. The
revised harness accounts explicitly for all offers/rejections. The final
900.193-second control soak processed 14,400/14,400 orders at 16/s
with 15 kill/snapshot injections, correct cash/position and zero duplicate accounting.
Queue-inclusive p99 was 80.837 ms and p99.9 2446.243 ms:
successful safety is not a low-tail-latency SLO. Earlier runs and failures are retained.

The final integrated soak completed 3,601 ticks / 7,202 simulated orders
over 900.789 seconds, with 15 disconnect/reconcile/kill/snapshot/rearm injections.
Its committed-fill p50/p99 were 8.913/94.139 ms.
Final position is zero and cash equals the independent model. Exact data are in
[soak_test_results.json](../results/production/2026-12-19/final/soak_test_results.json), with exact elapsed
time, intended tick rate, fills, CPU/RSS, final state hash and injected faults.
The integrated committed-fill p99 was 94.139 ms,
and intended-arrival-to-completion p99 was 3221.850 ms.
These tails fail a low-latency production expectation despite correct accounting.
Python-process peak RSS was 37.40 MiB for control and
47.60 MiB for integrated simulation; native-child RSS was not recorded in the latter.
The two final soaks ran concurrently on CPUs 5 and 4 respectively, sharing disk,
without system tuning. Integrated simulation configures a 10,000/s submission
ceiling; the control soak uses 100/s. These are explicit simulation profiles,
not evidence that the default 100/s integrated profile meets latency targets.
1h/6h/24h/72h runs are NOT TESTED. Neither 15-minute run proves 24-hour stability.

## Historical regression and performance

All six new native runs reached **268,744,780 records / 8,251,407,909 bytes**.
Full market: **263,241,937 book events, 8,906 symbols, 264 independent reference
comparisons**, no malformed/unsupported records or timestamp regressions, and
matching event digests across modes. Final active historical orders: zero.
The final native historical binary SHA-256 matches the captured regression
binary even after adding unused inline checkpoint APIs. No full durable Python
all-market run is implied; its default 64-instrument scope is distinct.

New native p50: AAPL book **160 ns**, full-market book **360 ns**, parsing
**30 ns**, best bid/ask **20 ns**, AAPL order-ready **421 ns**, full-market
order-ready **681 ns**. Three uninstrumented full-market repetitions took
184.160–190.484 seconds, median **188.030 s / 1.429M records/s**, about 258.5 MiB
RSS. Full independent-reference mode used about 500.5 MiB and 945.885 s.

Baseline medians were 161/381 ns books, 441/712 ns order-ready and 1.276M records/s.
Different CPUs, allocator/configuration, caching and background activity prevent
a causal optimization claim. Durable FULL admission measured **746.232 us p50**;
complete local durable ITCH-to-fill **7.200 ms p50 / 17.783 ms p99** in 1,000
ticks. These milliseconds include added functionality and are not HFT production
latency. The original physical generic/copy order-TX publication p50 remains
3.807 us; wire latency and real Nasdaq execution are NOT MEASURED.

Nine final native load trials delivered 900,000/900,000 events without drops or
gaps. 1.1M/s met the short-window delivery-rate criterion; 1.5M/s achieved 1.323M/s
and 2M/s achieved 1.331M/s with a full queue. Overload is retained and labeled.
The earlier 90-trial/23M-event study remains preserved. Neither establishes
million/s throughput with Python journals and all production safeguards.

## Remaining limits and reproduction

Complete OUCH attributes/replace/modify/corrections, remote feed recovery and
reconciliation services, full risk hierarchy/review, multi-host partition-safe
HA, power-loss tests, long soaks, dependency vulnerability scan, deployed
monitoring and independent operational/security/compliance review remain gaps.
Protected VFIO is firmware blocked; no BIOS/IOMMU/DMA protection was weakened.
Hardware counters remain denied by perf_event_paranoid=4. No live orders,
driver changes, commits, branches, pushes or service installation occurred.

```bash
# Smoke: build, tests, durable/integrated benchmarks, faults and evidence.
./scripts/production_validate.sh --profile quick --cpu 0 --producer-cpu 1

# Full native history, reference, loads, sanitizers, fuzz and both local 15m soaks.
./scripts/production_validate.sh --profile full --dataset Data/nasdaq_full.bin \
  --cpu 0 --producer-cpu 1 --repetitions 3 --soak-rate 16 \
  --integrated-soak-seconds 900 --integrated-soak-rate 4

# Independent progressive control-layer soak; choose 3600/21600/86400/259200.
./scripts/production_validate.sh --profile standard --historical none \
  --cpu 0 --producer-cpu 1 --soak-seconds 3600 --soak-rate 1
```

Long runs can safely hit explicit disk/event limits; inspect results rather than
increasing limits to disguise failure. The integrated venue transcript caps runs
at 7,500 ticks; unrestricted 24-hour integrated operation needs rotation/recovery
work. Choose two allowed CPUs on distinct physical cores. Full reference plus
multiple full-day trials and soaks takes tens of minutes to over an hour here.

All compact JSON/CSV/log/chart evidence lives at `results/production/2026-12-19/final`;
raw/large private working artifacts remain under `results/local/`. The archive
contains original source manifests and failures, not database files or Nasdaq
raw data. [Architecture](ARCHITECTURE.md), [protocols](PROTOCOL_SUPPORT.md),
[risk](RISK_MANAGEMENT.md), [recovery](CRASH_RECOVERY.md), [HA](HIGH_AVAILABILITY.md),
[security](SECURITY.md) and [operations](OPERATIONS_RUNBOOK.md) describe scope.
