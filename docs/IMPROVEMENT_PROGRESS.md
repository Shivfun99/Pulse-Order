> Final update, 20 December 2026: the native strict soak passed in 900.230 seconds, 3,601 ticks / 7,202 fills, zero rejects and zero final backlog. See [final evidence](IMPROVEMENT_REPORT.md). Earlier progress entries below are retained as history.

# Native integration progress — 20 December 2026

The native financial owner now integrates feed arbitration, ITCH/book/strategy,
portfolio risk, OMS, order encoding, matching, accounting, one binary journal,
coordinated snapshots and fenced shared-storage recovery. Python remains outside
its steady per-order path. Existing validation profiles use this native integrated
leg by default; `--python-reference` preserves the previous baseline.

The current acceptance run has passed 37 CTest checks (including the 44 production
reference tests), 36 ASan/UBSan/LeakSan checks and six ThreadSanitizer checks.
The independent full-day reference reached all 268,744,780 records with 264 state
comparisons. Memory/strict/group/async execution measurements and all 14 paced
load trials are recorded. Several loads fail freshness/admission guards; stable
capacity and the tail-latency objectives remain unproven.

The current 15-minute and one-hour soak gate remains unfinished. An earlier
one-hour attempt failed after 72 seconds and its nonflat financial state and
recovery are preserved. No long run becomes PASS from progress alone. Read the
[current completion gates and measurements](IMPROVEMENT_REPORT.md) for the latest
completed evidence. The unchanged repository checklist remains 79/100.

All work stays uncommitted on main. The assessment below is retained as history.

# Performance and production hardening progress — 19 December 2026

Branch: main. All changes are uncommitted. The complete institutional-grade
request is **incomplete**; the verified incremental pass below is finished.
The original fixed local checklist remains **79/100**, not certification.

Evidence: `results/production/2026-12-19/improvement_204715`.
Private raw runs: `results/local/improvement_20261219_204715`.

| Requested phase | Current outcome |
|---|---|
| 1. Baseline | Source archive, Git diff/revision, environment and hashes preserved; all 221 prior publication files unchanged |
| 2. Profiling | cProfile, overlapping stage timers and Python wall-stack flame graph; opaque native/kernel stages and GIL attribution remain incomplete |
| 3. Queue tails | Chunked bounded RPC and atomic market packets reduce repeated median; stale hedge failure retained; 5 ms fill / 10 ms queue p99 SLOs remain unmet |
| 4. Native migration | Independent native financial kernel verified; full production OMS/risk/execution migration incomplete; Python remains authoritative |
| 5. Durability/snapshots | Candidate bounded strict/group/async journal and concurrent durable-prefix snapshots verified; not promoted into active financial path; rotation/compaction pending |
| 6. Native OMS/risk integration | Existing basic native OMS microbenchmarked; complete safeguard equivalence incomplete |
| 7. OUCH | Official 4.2 audit and conformance matrix updated; wire U/M, corrections and full attributes incomplete |
| 8. Book/network | Six paired 25M-record heap/pool trials plus pooled reference passed; pool slower, default retained. Read-only NIC advertises XDP mask zero and software timestamps only |
| 9. HA/recovery | Existing seven SIGKILL boundaries and three gated takeovers revalidated; no new multihost/partition proof |
| 10. Correctness/tools | 31 CTest + 44 production tests; 100k accounting comparisons; ASan/UBSan/LeakSan and journal/snapshot TSan pass; final two native fuzz campaigns 301 seconds each |
| 11. Historical | All 268,744,780 records to EOF; 8,906 symbols, 264 reference checks, same digest and dataset SHA; no complete native durable all-market replay |
| 12. Loads | Paired durable trials, isolated component/journal/snapshot measurements and retained native load evidence; complete durable capacity/load sweep incomplete |
| 13. Soak | Contended run failed at 716.838s with +10 position. Controlled run passed 900.450s / 3,601 ticks / 7,202 orders / 15 injections; 1h/6h/24h not run |
| 14. Report | Fixed rubric retained at 79, eight charts plus explicit missing drift data, raw failure preserved; no production-ready designation |

Repeated uninstrumented FULL-durable tick-to-fill median of trial medians:
6.207 → 4.644 ms. Controlled soak committed-fill p50/p99 6.320/19.278 ms;
queue-inclusive p99 27.149 ms, maximum 342.738 ms. Workload/storage conditions
vary, so lower tails do not prove the earlier multi-second defect fully resolved.

The workspace/state storage is USB-connected ZEB-SD13/ext4, not the internal NVMe.
No NVMe comparison, power-loss test, mount change, host network/security change,
live order, branch, commit, push or deployment was performed. Missing native
semantics and long-duration/certification gates remain explicit. Candidate kernels
must not replace established controls until equivalent tests pass.
