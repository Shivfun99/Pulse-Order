# Documentation index

Current canonical documents are listed first. Dated reports and earlier implementations remain available as evidence; their old limits and measurements are not current native deployment instructions.

| Topic | Canonical guide |
|---|---|
| Build, demo, current numbers and limitations | [README](../README.md) |
| System boundaries, ownership, rationale and threads | [System design](architecture/SYSTEM_DESIGN.md) |
| Displayed MBO data structures and event flow | [Order book](architecture/ORDER_BOOK.md) |
| Native execution, four persistence sequences, snapshots and local authority | [Native execution](NATIVE_EXECUTION.md) |
| Generic/copy AF_XDP rings, ownership, timing and hardware | [Networking](architecture/NETWORKING.md) |
| Exact DPDK implementations and hardware blocker | [DPDK](architecture/DPDK.md) |
| Dataset provenance, download and verified binary example | [ITCH](protocols/ITCH.md) |
| All timing boundaries and operating-envelope policy | [Benchmark methodology](PERFORMANCE_METHODOLOGY.md) |
| Current results, source artifacts and 12 charts | [Benchmark results](performance/BENCHMARK_RESULTS.md) |
| Original unchanged readiness criteria | [Readiness audit](PRODUCTION_READINESS_AUDIT.md) |
| Final native optimization and completed soak | [Improvement report](IMPROVEMENT_REPORT.md) |
| Cleanup, dependencies, retention and final validation | [Repository audit](maintenance/REPOSITORY_AUDIT.md) |

## Operational and protocol guides

- [AF_XDP probe operation](AF_XDP_PROBE.md), [hardware bypass guard](HARDWARE_BYPASS.md), [recorded hardware limits](HARDWARE_LIMITATIONS.md).
- [Operator runbook](OPERATIONS_RUNBOOK.md), [crash recovery](CRASH_RECOVERY.md), [local availability](HIGH_AVAILABILITY.md), [security implementation](SECURITY.md). These include Python reference-service controls; native authority is described separately above.
- [Protocol subset matrix](PROTOCOL_SUPPORT.md), [order lifecycle](ORDER_LIFECYCLE.md), [risk](RISK_MANAGEMENT.md), [exchange certification gaps](EXCHANGE_CERTIFICATION_READINESS.md).
- [Original single-symbol replay](NASDAQ_REPLAY.md), [small local exchange](LOCAL_EXCHANGE.md), [historical benchmark CLI](COMPLETE_BENCHMARKS.md), [earlier packet benchmark CLI](BENCHMARKS.md).

## Preserved historical reports

[Complete historical benchmark](COMPLETE_BENCHMARK_REPORT.md), [production benchmark](PRODUCTION_BENCHMARK_REPORT.md), [19 December readiness](PRODUCTION_READINESS_REPORT.md), [native durability candidate](NATIVE_DURABILITY.md), [earlier Python architecture](ARCHITECTURE.md), [implementation plan](BENCHMARK_IMPLEMENTATION_PLAN.md), [initial project review](PROJECT_REVIEW.md), [production progress](PRODUCTION_PROGRESS.md), [improvement progress](IMPROVEMENT_PROGRESS.md) and [level3 packet results](level3/FINAL_RESULTS.md) retain engineering history. Their dates/scopes must accompany quotations. No historical benchmark or failed run was deleted to improve presentation.
