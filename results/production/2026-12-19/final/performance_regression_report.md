# Performance scope and regression assessment

The baseline native full-market median was 1.276M records/s (five runs). New
hardened native full-day throughput repetitions are in throughput.csv; the book
and order-ready measurements remain separate from Python persistence.

The durable control-plane path adds interpreter work, state copying, JSON,
portfolio validation and SQLite commit. The integrated path additionally uses
local pipes, native decoding/matching and separate durable client/venue commits.
These are different functionality and timing boundaries; a ratio is not the
isolated causal overhead of risk, telemetry or fsync. Background work, CPUs,
allocator and cache conditions differ. No 2M/s safeguarded production claim.

An initial unbounded terminal-state-copy benchmark and bounded 16-terminal
benchmark are preserved in the original production evidence root. Bounding
terminal state materially lowered observed admission costs; the comparisons
were sequential, not randomized controlled trials. cProfile results are in
additional_measurements/control_profile.json. perf hardware counters were
denied by perf_event_paranoid=4; no security setting was changed.

Zero-allocation objectives and institutional tail SLOs are not established.
See PRODUCTION_BENCHMARK_REPORT.md for exact timing boundaries and failures.
