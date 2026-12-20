# Verified evidence, 19 December 2026

See [the report](../../docs/COMPLETE_BENCHMARK_REPORT.md) and canonical summary/CSV files.
Raw bounded samples and source snapshots remain in ignored results/local/ suites.
Original AAPL simulator timings are superseded by the supplemental suite;
original AAPL cached load used pooling. The later [physical AF_XDP engine run](physical_afxdp_engine/)
is verified in generic/copy mode. Its 3.807 µs order-response median is separate
from isolated replay timings. Physical wire and external-exchange latency were
not measured. Earlier blocked attempts remain preserved as historical evidence.

The [tail study](LOAD_TAIL_REPORT.md) adds 90 rate trials / 23 million real-data
events, all lossless, with p99/p99.9/p99.99, variation, queue/backlog and accounting
counters. [Synthetic runner integration](runner_end_to_end/) passes the complete
offline workflow and is excluded from real-data performance aggregates.
