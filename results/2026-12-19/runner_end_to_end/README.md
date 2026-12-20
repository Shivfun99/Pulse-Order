# Synthetic runner integration check

This successful check executes the unified command through CMake configure/build,
26 CTests, complete reference validation, both allocator replays, uninstrumented
replay, component matching, cached load, burst modes, correctness accounting,
CSV/JSON/report export and chart generation. AF_XDP and DPDK were disabled by
the offline component selection; neither was required to configure or build.

The independent framed fixture contains 110,040 records / 4,181,368 bytes,
including 110,032 book additions, AAPL directory/trading state and O/S/Q/M/E/C
session markers with increasing timestamps. It intentionally produces zero
orders, covering the repaired empty-order chart case. Reference/deterministic
comparisons, load delivery checks, and all 26 CTests passed. Final status:
OFFLINE_COMPLETE. A preceding attempt exposed the missing raw file for an empty
order distribution; its local logs remain in results/local/runner_e2e_20261219.
The chart code now skips zero-sample series, and a regression test covers it.

These are synthetic integration results, excluded from the published real-data
latency and throughput aggregates. Detailed source snapshots/raw samples remain
under results/local/runner_e2e_fixed_20261219/.
