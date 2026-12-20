<!-- optimization-sprint:begin -->
# Final optimization sprint — 20 December 2026

**Sprint status: PASS. Original readiness checklist: 79/100.**
The native financial architecture is retained. Required intent and execution durability, risk, freshness, accounting and recovery controls remain enabled. This is a local simulator, not an exchange-certified deployment.

## Measured causes and changes

The previous async writer waited for its 10 ms periodic timer even when a caller explicitly requested durable intent. An explicit request now wakes and synchronizes the required written prefix immediately. Async execution publication still has weaker guarantees and can precede sync.

Strict mode previously raced the producer, synchronizing intermediate feed/mark/intent fragments. Integrated strict transactions now collect records until the owner requests a durability barrier; the standalone one-record strict contract is unchanged. A hedged pair still requires durable intent and durable execution publication for each leg: four logical strict barriers, with no early acknowledgement. Duplicate single-order barrier calls were removed. The integrated WAL reserves extents in bounded 4 MiB increments using KEEP_SIZE: logical EOF and record/replay framing are unchanged. Allocation failure halts admission; allocation cost remains inside measured writer time.

Group collection now uses the oldest queued record’s absolute deadline, flushes at its batch threshold, and permits an explicit commit request to flush earlier. Sixteen short batch/window configurations were screened; only two finalists were repeated. The initial screen predates KEEP_SIZE preallocation; finalists are remeasured on the final binary. The selection criterion and every unsuccessful trial remain in raw evidence. Large owner batches amortize syncs but also make early orders wait for the group; this trade-off is distinct from storage outliers.

The CPU change bounds instrument scans to initialized slots and skips zero-value portfolio accounts. It preserves all financial arithmetic checks. Book/parser structures were unchanged; their earlier full-day/reference evidence is reused.

## Controlled before/after measurements

Identical 1,000-tick unpaced runs use the same mode, owner batch, journal window, CPUs, follower and final snapshot settings. Both versions are frozen in per-run identity files. Separate runs still experience storage/scheduling variation. Tick→fill ends at first-leg publication, excludes input queueing and network, and includes timer overhead.

| Mode | Before p50 / p99 | After p50 / p99 | Before / after hedged ticks/s | Before / after journal syncs |
|---|---:|---:|---:|---:|
| memory | 3.186 / 5.270 µs | 2.915 / 5.300 µs | 148,736.616 / 158,648.971 | 0 / 0 |
| strict | 2,874.797 / 8,258.176 µs | 1,970.279 / 6,125.941 µs | 165.555 / 211.955 | 4799 / 4005 |
| group | 28,751.572 / 88,904.424 µs | 26,635.276 / 35,272.441 µs | 1,185.142 / 1,337.235 | 198 / 192 |
| async | 9,720.281 / 14,034.321 µs | 8,928.964 / 12,064.220 µs | 2,447.046 / 3,076.104 | 40 / 58 |

Every completed hedged tick contains two orders. These 1,000-tick runs support p99, but not p99.9/p99.99. Total sync counts include initialization/final flush; optimized reports also separate measured-run records, sync requests, blocking waits, writer wake-up delay and CPU time.

## Selected CSV: mode and latency boundaries

`results/local/stage_20261220_101213/async/latency.csv` is **async**, with durable execution publication **False**, rate **0** (unpaced burst; no fixed offered messages/s), owner batch **64**, journal batch **64**, collection window **100 µs**, preallocation **True** and follower **True**. It completed 1,000 ticks / 2,000 orders in 0.230 s: **4,356.132 ticks/s** or 8,712.264 orders/s. All 1,000 offers completed with 0 rejects. The first-leg publication p50 of 3.567 ms is an async service measurement, not strict committed-fill latency.

The burst left 975 queued ticks when offering ended and drained after 181.710 ms. This explains large input waiting without demonstrating continuously growing queues at a paced operating rate.

Order-ready p50 is 3.476 µs. Its scope includes Mold/ITCH decoding, book and strategy, market/portfolio updates, binary journal record encoding/CRC/enqueue and timing overhead. Matching and execution accounting occur after order-ready; their faster medians cannot explain that interval. Risk/OMS/encoding medians also cannot be added or subtracted to attribute a different interval. The same run set measured 1.543 µs in memory mode; persistence work differs. The CSV lacks paired per-event CPU-stage attribution, so a causal numerical regression is not established.

The selected run has only 54 sync samples: fdatasync p50 3.101 ms, p95 4.646 ms, maximum 6.472 ms; p99 is unsupported. Journal occupancy peaked at 384/1024 records, with 0 rejects, queue p50 351.410 µs and p99 4.817 ms. Completion wake-up delay averaged 7.526 µs, maximum 37.851 µs. Recorded I/O waits dominate that notification cost. The sync timings include filesystem/device waits and descheduling; they do not isolate each layer’s contribution.

Selected group configuration: owner batch **4**, journal batch **64**, maximum collection window **100 µs**. Score: `Separate owner group from writer batch: prefer both service p50 <3ms and p99 <10ms in two repeats, then maximize worse-run throughput; otherwise maximize throughput/(1+p99/10ms)`. Async operating-rate tests use owner batch 1 to avoid conflating asynchronous durability with a 64-order latency batch.

The focused follow-up separates owner group size from writer record count, avoiding tiny writer batches that split one logical transaction. Its two repeated small-group comparisons are retained below.

| Owner / writer batch | Worst repeated service p50 | Worst p99 | Lower repeated ticks/s |
|---|---:|---:|---:|
| 4 / 64 | 3.065 ms | 11.469 ms | 587.433 |
| 16 / 64 | 9.934 ms | 21.031 ms | 812.077 |

## Paced operating envelope and queue latency

Open-loop arrivals retain scheduled time. Two independent confirmation runs are required, with at least 1,000 samples and ten seconds each. Acceptance requires complete delivery/accounting, zero rejection, bounded/no-growing backlog, at least 98% offered throughput, maximum arrival-to-fill below 500 ms, and repeat queue p99 within 2× or 10 ms. This documented local envelope is broader than the 10 ms p99 stretch target and is not an absolute maximum.

| Mode | Confirmed ticks/s | Queue-inclusive p99, both repeats | Service p50, both repeats | 150% test |
|---|---:|---:|---:|---|
| memory | 1000 | 0.144 / 0.143 ms | 3.657 / 3.597 µs | PASS |
| strict | 16 | 23.873 / 21.266 ms | 2,310.598 / 2,315.266 µs | PASS |
| group | 16.0 | 18.547 / 9.610 ms | 2,217.393 / 2,203.667 µs | PASS |
| async | 64 | 4.428 / 5.723 ms | 1,071.040 / 1,075.018 µs | FAIL |

**The async 150% trial failed closed at 96 ticks/s.** It offered 856 ticks and completed 758; one additional tick executed its first leg before the authority/feed gate stopped the hedge. The retained state has 1,517 executions and position +10. Recovery on a copy retained that exposure, advanced to epoch 2, remained disarmed and reconciled the unrouted intention without resending it. This failed overload run is not an operating-rate or flat-account success.


The unchanged risk ceiling is 10,000 submissions/s, or approximately 5,000 hedged ticks/s. Exploration stays below it. A 150% test that completes is above the chosen operating point, not proof that the engine reached saturation; separate bounded-queue and kill-during-sync regression tests cover fail-closed behavior.

## Workspace storage measurements

| Write size | Preallocated | Sync minimum | p50 | p99 |
|---|---|---:|---:|---:|
| 96 B | False | 822.985 µs | 2,158.663 µs | 4,215.955 µs |
| 96 B | True | 375.826 µs | 966.835 µs | 5,392.214 µs |
| 4096 B | False | 864.654 µs | 2,251.307 µs | 3,237.939 µs |
| 4096 B | True | 835.719 µs | 924.655 µs | 4,243.286 µs |

Each storage case records 1,000 write/fdatasync pairs on newly created workspace files. This measures syscall wall time on USB ZEB-SD13/ext4, including scheduling, not physical flash latency. The integrated preallocation change preserves the authoritative WAL format, flush guarantees and disk setup.

## Stretch objectives

| Objective | Observed | Status |
|---|---:|---|
| AAPL book p50 <150ns (unchanged historical evidence) | 160.000 ns | FAIL |
| Full-market book p50 <300ns (unchanged historical evidence) | 360.000 ns | FAIL |
| Native order-ready p50 <1.5µs | 1,533.000 ns | FAIL |
| Native fill p50 <2µs | 2,915.000 ns | FAIL |
| Native fill p99 <5µs | 5,300.000 ns | FAIL |
| Strict fill p50 <2ms | 1,970,279.000 ns | PASS |
| Strict fill p99 <10ms | 6,125,941.000 ns | PASS |
| Selected group p50 <3ms, worse repeat | 3,064,643.000 ns | FAIL |
| Selected group p99 <10ms, worse repeat | 11,469,243.000 ns | FAIL |
| Native burst throughput >200,000 hedged ticks/s | 158,648.971 | FAIL |
| Selected group throughput >1,000 ticks/s, lower repeat | 587.433 | FAIL |
| Async p50 <2ms, paced owner batch 1, worse repeat | 1,075,018.000 ns | PASS |

Queue-inclusive 10 ms p99 is evaluated separately for each confirmed rate above. A supported delivery rate may still miss that stretch objective; it is not relabeled as a latency SLO pass.

## Verification and final soak

Verification: **PASS**. Release CTest covers 37 checks, including 44 production-reference tests, native accounting/risk differential checks, group commit and 24 SIGKILL boundaries plus snapshot/recovery/corruption/quota/fencing. Applicable ASan/UBSan/LeakSan and six ThreadSanitizer checks are recorded in the validation logs.

Final strict soak: **PASS**, 900.230 s, rate 4 hedged ticks/s, 3,601 offered / 3,601 completed ticks, 7,202 submitted orders, 7,202 fills, 0 rejected inputs and final backlog 0. Queue high water 1. Service p50/p95/p99: 4.864 / 6.827 / 12.792 ms; queue-inclusive: 4.972 / 6.999 / 12.888 ms.

Native peak RSS 92.699 MiB; process-tree peak 115.062 MiB. Native CPU 874.210 s (97.110% of one core). WAL grew 3,460,992 bytes; 14 background snapshots, 14 kill/reconcile/rearm checks. Follower caught up: True. A PASS includes per-pair financial invariants and exact final execution counts. No duplicate executions or accounting violations were observed on successful runs. Fifteen minutes does not prove long-term stability.

## Requirement status and remaining blockers

| Requirement | Status |
|---|---|
| Durability barriers and journal profiling | PASS |
| Bounded deadline-aware group batching and 16-case screening | PASS |
| Repeated operating-rate confirmations in four modes | PASS |
| Focused native CPU optimization | PASS |
| All performance stretch targets | PARTIAL |
| Correctness, reference, crash recovery and sanitizers | PASS |
| Exactly one final 900-second integrated soak | PASS |
| Full historical reference reused for unchanged book/parser | PASS |
| Evidence, documentation and unchanged readiness rubric | PASS |
| Long-term stability and live exchange certification | NOT TESTED |

The original checklist remains **79/100**, with unchanged weights and no migration bonus. Unmet stretch objectives, storage-sensitive tails, complete hot-path allocation elimination, live protocol certification, multi-host HA and long-term stability remain explicit limits. No branch, commit, push, live order, driver/security change or storage-flush weakening was performed.

Reproduce after a Release build (the complete command includes exactly one final 900-second soak):

```bash
cmake --build build-production --parallel 2
python3 -B scripts/production/optimization_sprint.py \
  --output results/local/optimization_reproduction \
  --build-dir build-production --cpu 4 --peer-cpu 5
```

Private raw evidence: `results/local/optimization_final_20261220`. Compact publication: [`results/production/2026-12-20/optimization`](../results/production/2026-12-20/optimization/requirements.json). The frozen historical baseline binary stays private; the complete command measures the current version. Previous full-day reference and earlier failed/aborted soak evidence are preserved below.

<!-- optimization-sprint:end -->
<!-- native-migration:begin -->
# Native execution migration — 20 December 2026

**Current gate status: PARTIAL. Repository checklist: 79/100.**
The financial simulation now runs inside the existing native executable. Python is outside steady per-order execution. This does not establish production readiness, a live gateway, zero-copy networking or stable tail latency.

[Architecture, contracts and exact commands](NATIVE_EXECUTION.md) · [Machine-readable gates](../results/production/2026-12-20/native_migration/completion_gates.json)

## What was integrated

The previously separate journal/accounting/snapshot kernels lacked a native portfolio owner, durable OMS transitions, execution identity retention and coordinated venue/book replay. `ExecutionEngine` now supplies that owner. Native MoldUDP64 A/B arbitration feeds ITCH/book/strategy; risk and OMS reserve exposure, encode the order and wait for durable intent before matching. Execution accounting and identities enter the same WAL before strict/group publication into bounded response queues. Native prefix snapshots recover book/feed cursor, portfolio and simulator together. A native local follower verifies records and can promote only by acquiring the original WAL fence.

Removed from this mode: per-order Python risk/accounting, recursive state copies, JSON/hex RPC, pipe reads/writes, native subprocess round trips and SQLite client/venue commits. The Python implementation is retained as an independent reference; its operator service and OUCH/Soup subset have not been silently converted to a deployed native gateway.

## Latency and persistence diagnosis

Reproducing the old durable profile on CPU 4 processed 1,000 hedged ticks. Python committed-fill p50/p99 were **4.458/18.637 ms**. The earlier repeated median-of-medians was 4.644 ms. Storage, scheduling and overlapping work vary, so separate runs are not a controlled causal speedup estimate.

Prior profiling found repeated SQLite commits, state copying and native pipe RPC. The new path removes those interpreter/IPC boundaries, but required write/sync latency remains. The workspace is USB ZEB-SD13/ext4, not the internal NVMe.

A paired 2,000-tick native trace measured sync overlap median **97.389%** of tick-to-fill wall time. Its slowest tick took **215.722 ms**: 0.089 ms overlapped write, 215.492 ms overlapped fdatasync, and 0.140 ms remained outside those intervals. Syscall wall time includes kernel/device waits and descheduling; it is not a measurement of physical flash latency.

The historical **94.139 ms fill p99 / 3.222 s queue-inclusive p99** run has no paired stage/syscall trace, so its exact individual causes cannot be recovered from aggregate percentiles. Current traces demonstrate I/O-dominated native slow intervals, and saturation tests explicitly account for offered work and backlog. An unpaced burst that offers work faster than durable service accumulates seconds of queueing; that does not establish capacity at that offered rate.

| Native mode | Tick→fill p50 | Tick→fill p99 | Hedged ticks/s | Contract |
|---|---:|---:|---:|---|
| memory | 3.937 µs | 7.033 µs | 120,441.268 | No execution-publication durability claim |
| strict | 3,548.042 µs | 14,556.445 µs | 115.399 | Durable intent and execution publication |
| group | 24,328.086 µs | 429,463.070 µs | 734.306 | Durable intent and execution publication |
| async | 10,208.891 µs | 16,664.153 µs | 2,070.166 | No execution-publication durability claim |

Each hedged tick submits two orders. Tick→fill ends at publication of the first leg; hedge time, whole-run throughput and scheduled-arrival latency are reported separately. Group/async batching differs from strict batch 1. No timer overhead is subtracted and no slow samples are filtered.

The four mode runs retain 1,000 tick samples each: p99 is published; p99.9 and p99.99 are not supported by those sample counts. Individual stage medians overlap and must not be added to reconstruct end-to-end latency.

| Component and mode | Samples | p50 | p99 |
|---|---:|---:|---:|
| Tick→order ready (memory) | 1000 | 2.073 µs | 4.228 µs |
| Risk reservation (memory) | 1000 | 0.792 µs | 0.832 µs |
| OMS intent transition (memory) | 1000 | 0.481 µs | 0.501 µs |
| Order encoding (memory) | 1000 | 0.020 µs | 0.031 µs |
| Simulated matching (memory) | 1000 | 0.160 µs | 0.200 µs |
| Execution accounting (memory) | 1000 | 0.511 µs | 0.821 µs |
| Journal enqueue (strict) | 1000 | 1.422 µs | 8.927 µs |
| Journal batch write (strict) | 4765 | 14.147 µs | 186.220 µs |
| Journal batch fdatasync (strict) | 4765 | 1,153.376 µs | 6,768.390 µs |
| Journal queue wait (strict) | 10022 | 10.700 µs | 3,863.124 µs |
| Durability wait before publication (strict) | 1000 | 1,902.713 µs | 10,263.544 µs |

The following unpaced 1,000-tick bursts include waiting for earlier ticks in the bounded input queue. They are saturation diagnostics, not latency at a sustained offered market rate. Paced tests follow below.

| Mode | Scheduled arrival→fill p50 | Scheduled arrival→fill p99 |
|---|---:|---:|
| memory | 4.125 ms | 7.929 ms |
| strict | 5,056.709 ms | 8,536.437 ms |
| group | 1,011.044 ms | 1,275.597 ms |
| async | 198.050 ms | 370.515 ms |

## Loads, tails and resource bounds

The complete durable path was offered 25%, 50%, 75%, 90%, 100%, 110% and 150% of its finite saturation calibration, for strict and group modes. The per-trial CSVs retain p50/p95/p99/p99.9/p99.99 only when sample counts support them. The queue has 8,192 slots, explicit offer/reject/completion counters, arrival/dequeue ages, high water and one-second windows. Stale overload halts admission; failed and partial trials remain included.

| Mode | Fraction | Offered ticks/s | Achieved ticks/s | Result | Queue-inclusive p99 |
|---|---:|---:|---:|---|---:|
| strict | 25% | 25.141 | 25.161 | PASS | 23.987 ms |
| strict | 50% | 50.282 | 47.997 | PASS | 920.676 ms |
| strict | 75% | 75.424 | 65.462 | FAIL | — ms |
| strict | 90% | 90.508 | 62.282 | FAIL | — ms |
| strict | 100% | 100.565 | 48.186 | FAIL | — ms |
| strict | 110% | 110.621 | 41.226 | FAIL | — ms |
| strict | 150% | 150.847 | 39.507 | FAIL | — ms |
| group | 25% | 422.832 | 421.288 | PASS | 36.605 ms |
| group | 50% | 845.663 | 498.288 | FAIL | 823.685 ms |
| group | 75% | 1,268.495 | 442.379 | FAIL | — ms |
| group | 90% | 1,522.194 | 1,518.379 | PASS | 329.378 ms |
| group | 100% | 1,691.326 | 1,137.189 | FAIL | 1,012.534 ms |
| group | 110% | 1,860.459 | 1,842.411 | PASS | 505.199 ms |
| group | 150% | 2,536.990 | 977.606 | FAIL | 1,016.491 ms |

Highest tested finite sustained rates: `{'strict': 25.141201673627, 'group': 1860.4590400906}`. These short trials and their actual background workload do not prove an infinite-duration maximum. The nonmonotonic successes and failures show storage/scheduling variability; a stable capacity ceiling has not been established. A delivery PASS does not mean the 10 ms queue p99 objective passed.

## Correctness, recovery and soaks

The reference differential suite compares 3,105 transitions across 600 randomized orders, including early/partial fills, replacement outcomes, cancellation races and duplicates after terminal recycling. The existing 100,000-fill Fraction accounting comparison is retained. Integrated tests exercise 24 real SIGKILL cases across strict/group/async, plus shared-storage takeover, corruption, quota failure and full book/feed/financial snapshot restore. Strict/group output consumers verify each published response has crossed its required durability watermark.

The first contended one-hour attempt **failed after 72.001 s** at the one-second freshness guard. It completed 283 hedged ticks plus one filled buy: position +10, cash −6,670, cost 1,010 and realized PnL −5,660. The unsubmitted hedge remained reserved. Reconciliation on a copy rejected that unsent intention without a resend; position and 567 executions remained unchanged. The original failed WAL is preserved.

| Final soak | Status | Actual elapsed | Complete hedged ticks | Published fills | Native peak RSS |
|---|---|---:|---:|---:|---:|
| 900s | NOT FINISHED | — s | — | — | — MiB |
| 3600s | NOT FINISHED | — s | — | — | — MiB |

| Completed soak | Tick→fill p50 / p99 | Queue-inclusive p50 / p99 | Process-tree peak RSS |
|---|---:|---:|---:|

Per-run identity files include summed Python-orchestrator/native-child RSS, thread/descriptor peaks and resource samples. The 24-hour soak is **NOT TESTED**; its exact continuation command is in the native execution guide.

Full independent-reference replay reached **268,744,780 records**, 263,241,937 book events and 8,906 symbols, with 264 comparisons and digest **3365594997603508311**. It took 1127.384 s in reference mode, with overlapping work and CPU migration. This is not a fresh maximum-throughput or all-market durable OMS claim. The earlier maximum-throughput median was 1.429M records/s; the book implementation was preserved.

## Mandatory completion gates

| Gate | Status | Evidence |
|---|---|---|
| 1. Native journal in actual execution | PASS | strict/native_execution.json |
| 2. Native accounting in actual execution | PASS | strict/native_execution.json; native differential CTest |
| 3. Native coordinated snapshot/recovery | PASS | all_tests.log: native_execution, native_feed, native_recovery |
| 4. Native OMS and portfolio risk together | PASS | native_execution CTest; strict native pipeline |
| 5. Complete native tick-to-fill measured | PASS | memory/latency.csv |
| 6. Strict durable tick-to-fill measured | PASS | strict/latency.csv |
| 7. Group durable tick-to-fill measured | PASS | group/latency.csv |
| 8. Queue-inclusive controlled sustained load | PASS | load/load_results.json; per-trial queue_windows.csv (measurement gate, not an SLO pass) |
| 9. Existing correctness guarantees verified | PASS | 37 CTest checks, including 44 reference production tests; native differential and lifecycle cases |
| 10. Integrated native crash recovery | PASS | native_recovery CTest: 24 SIGKILL boundaries + takeover/corruption/quota; native_standby |
| 11. Full historical independent reference | PASS | /home/shiv/Pulse-Order/results/local/native_migration_20261220/full_reference/counts.json; book/reference path, not all-market durable OMS |
| 12. 15-minute and one-hour native soaks | NOT TESTED | soak_900s/native_execution.json; soak_3600s/native_execution.json |

## Readiness and remaining limits

Recalculating the original unchanged weighted criteria retains **79/100**. No points were added for migration. This is a repository-wide checklist that includes retained reference capabilities, not native deployment certification. External OUCH conformance, operator-service migration, all-market durable financial replay, multi-host HA, journal rotation/compaction, independent review and physical wire/zero-copy measurements remain outside the verified scope. The 2 µs native median, 1 ms strict median, 5 ms durable p99 and 10 ms queue p99 are stretch objectives, not claims. Full-pipeline zero allocation is not established.

All previous evidence and uncommitted work remain on main. No commit, push, branch, real trade, NIC/driver change, IOMMU change or security weakening was performed.

<!-- native-migration:end -->

The December 19 assessment below is retained as historical evidence; its candidate-only status predates the native owner.
# Measured performance and hardening pass — 19 December 2026

The requested complete institutional-grade migration is **incomplete**. This pass
measures existing bottlenecks, makes two contained improvements and validates
candidate native persistence/accounting components. The original 79/100 rubric
and published evidence are retained; there is no new production-ready or
certification designation. Current machine evidence is collected separately in
[`improvement_204715`](../results/production/2026-12-19/improvement_204715/README.md).

## What changed and why

Profiling 1,000 synthetic ITCH ticks and 1,000 explicit hedges found 12,009 SQLite
commits and approximately 505,000 one-byte pipe reads/select calls. cProfile
recorded 8.53 seconds in SQLite execute calls, 2.54 seconds in recursive state
copying, and 2.30 seconds in native RPC, within a 19.09-second instrumented run.
These inclusive figures overlap. They support the existence of storage/encoding/
interpreter/IPC costs; they do not isolate GIL contention or physical SSD latency.

Read-only mount/device inspection shows this workspace and benchmark state on
**ext4 `/dev/sda2`, USB-connected ZEB-SD13**. The machine's internal WD NVMe is
not the storage used by these runs. This matters when interpreting synchronous
commit tails; no NVMe comparison was performed and no partitions/mounts were
changed. Native unit-test temporary directories use `/tmp` tmpfs; journal/snapshot
performance trials use the workspace filesystem. SIGKILL remains process-crash
testing, never a claim of device power-loss durability.

The native adapter now uses bounded chunk reads, a total response deadline and
permanent failure after malformed/oversized/unsolicited/timeout responses. One
feed packet's session/market state is committed atomically in one FULL transaction
before admission. Client order and venue commits retain their contracts.

| Instrumented trial | Wall time | Python CPU time | SQLite commits |
|---|---:|---:|---:|
| Archived implementation | 19.043 s | 12.473 s | 12,009 |
| Chunk reads | 14.945 s | 8.446 s | 12,009 |
| Chunk reads + atomic packet state | 13.713 s | 7.509 s | 10,007 |

Three repeated **uninstrumented** trials per implementation, CPU 4 and the same
native binary, measured tick-to-committed-fill medians:

| Trial | Archived p50 | Updated p50 | Archived p99 | Updated p99 |
|---|---:|---:|---:|---:|
| 0 | 6.207 ms | 4.644 ms | 19.844 ms | 18.002 ms |
| 1 | 5.900 ms | 5.087 ms | 17.257 ms | 23.886 ms |
| 2 | 8.388 ms | 4.501 ms | 24.565 ms | 18.557 ms |

Median of trial medians: **6.207 → 4.644 ms**, about 25% lower. Tail variation
remains material. Execution order was AB/BA/AB, with no fixed frequency or isolated
storage and some overlapping tests. This is an observed local improvement, not
proof of a sustained latency SLO or a causal explanation of every tail.

## Native candidates and verification

[Native durability](NATIVE_DURABILITY.md) documents the bounded binary writer,
strict/group/async contracts, background prefix snapshots and checked accounting
kernel. These remain separate from the active Python OMS/risk and coordinated
recovery. The established implementation is preserved as a correctness reference.
Candidate accounting matches 100,000 independent Fraction-model fills; journal
tests include queue saturation, private ownership, corruption, sync/write failure
and four real SIGKILL boundaries. Snapshots restore an exact durable prefix while
further records append. Sanitizer and concurrency evidence is recorded separately.

The first isolated journal trial measured about 1,030 records/s strict/window 1,
and 27,035 records/s group/window 64. Batch/window and sync costs differ; neither
is complete trading throughput. The async test deliberately waits for each window
to flush, so its capacity is **not established**. Snapshotting a 960,032-byte,
10,000-record prefix took 1.944 µs to capture and 65.946 ms to publish; restoration
took 51.376 ms. Capture is not total snapshot latency or maximum trading pause.

A repeated final-source journal run measured about **723 records/s strict/window
1** and **21,206 records/s group/window 64**. Both trials are retained, with the
final binary/source identity. Storage-dependent variation prevents declaring a
fixed sustainable capacity from these short journal-only runs.

Isolated native component tests collected 100,000 samples after 1,000 warmups.
OMS submission p50 was 40 ns, ACK/partial/full-fill transitions 30 ns, reservation
release 30 ns and candidate partial-close accounting 30 ns. Timer median was
20–30 ns across the two trials and remains included. These are basic native components, not the full
Python risk hierarchy or durable trading latency. Raw tails are retained.

## Failure and full-day replay

The contended integrated soak **failed** after 716.838 seconds: 2,858 complete
hedged ticks plus one additional filled buy. The stale guard rejected its hedge.
Actual position remained **+10**, cash −58,170 ticks, cost 1,010 and realized PnL
−57,160, consistent with the executed legs. This is not a flat or successful run.
The stale limit was not relaxed. Failure reporting now retains partial-tick
samples/accounting and revokes admission; a regression test verifies that behavior.

A separate controlled 15-minute rerun is recorded in `soak_results.json`; consult
its actual status, elapsed duration and quantiles. It **passed 3,601 ticks / 7,202
orders over 900.450 seconds**, with 15 fault/checkpoint injections, flat final
position and independently matching cash/PnL. Committed-fill p50/p99 were
**6.320/19.278 ms**. Queue-inclusive p50/p99 were **8.264/27.149 ms** and maximum
**342.738 ms**. p99.9/p99.99 are unavailable with only 3,601 samples. These numbers
do not meet the requested 5 ms fill / 10 ms queue p99 targets. The run uses CPU 4 without concurrent
full-day replay/journal-throughput tests. Short tests/compilation and a CPU-3 fuzz
campaign overlapped part of it, so it is not a physically isolated-host result.
Reports now separate scheduled-arrival lateness, feed refresh, engine service,
queue-inclusive completion, hedge time and injected checkpoint/snapshot intervals.
Process-tree RSS, thread and descriptor counts include the native child.

Final checks: **31 native CTest checks and 44 production tests pass**. The four
candidate native/accounting-reference checks pass ASan/UBSan with LeakSan enabled;
both concurrent journal and snapshot tests pass TSan. The final seeded campaigns
executed **2,956,753 ITCH/checkpoint inputs and 1,396,062 journal/snapshot-header/
accounting inputs**, 301 seconds per target. Coverage counters were 809 and 184;
these are not line-coverage percentages. Earlier richer ITCH corpora/campaigns and
all failures remain preserved. Thirty-minute campaigns and complete native
OMS/protocol/config/replication fuzz coverage remain incomplete.

Full independent-reference replay again reached **268,744,780 records**,
**263,241,937 book events**, **8,906 symbols** and **264 reference comparisons**.
Digest **3365594997603508311** matches the preserved baseline. No malformed or
unsupported records; active orders zero at EOF. Reference mode took 1,096.094 s
with overlapping workload and approximately 500.5 MiB RSS. This is reference-mode
throughput, not a fresh maximum-throughput result. Dataset SHA-256 was rechecked.

Three paired 25M-record prefix trials compared the existing allocator modes.
Heap median was about **1.638M records/s**, pool median **1.468M records/s**.
All counts/digests matched, including a pooled independent-reference pass.
The pool was slower in this experiment, so the default remains unchanged. This
does not establish full-day maximum throughput or the 2M/s stretch objective.

All **221** files in the previous published evidence directory retain their
captured hashes. The historical native binary is byte-identical to the previous
full-history regression binary. Native book logic was not rewritten.

## Remaining work

The full native durable OMS/risk/execution path, protocol-equivalent OUCH U/M
and corrections, journal rotation/compaction, native coordinated financial/book
snapshots, complete durable capacity/load sweep, multi-host replication and
1h/6h/24h soaks remain incomplete. The candidate kernels do not justify removing
the established implementation. The multi-second queue-tail problem is not
declared solved by a lower median or a successful short run.

Read-only kernel queries report `r8169` XDP feature mask zero and no hardware
timestamp clock. Existing generic/copy I/O evidence remains valid; no new physical
wire or zero-copy latency was measured. Firmware, IOMMU, driver binding, host
networking and live-order routing were not changed. All work remains uncommitted
on main, with prior files/evidence preserved.
