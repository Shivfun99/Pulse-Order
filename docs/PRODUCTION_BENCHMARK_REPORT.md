> Historical report: retain its original workload/date. Current native results and completed final soak are in [benchmark results](performance/BENCHMARK_RESULTS.md); use the [documentation index](README.md) for current guidance.

# Production benchmark report

[Structured benchmarks](../results/production/2026-12-19/final/benchmark_summary.json) ·
[All timing fields](../results/production/2026-12-19/final/latency.csv) ·
[Throughput/counts](../results/production/2026-12-19/final/throughput.csv) ·
[Exchange cases](../results/production/2026-12-19/final/exchange_execution_latency.csv) ·
[Charts](../results/production/2026-12-19/final/charts) · [Methodology](PERFORMANCE_METHODOLOGY.md)

| Measured boundary | p50 | p99 | Scope |
|---|---:|---:|---|
| AAPL book mutation | 160 ns | 1.703 us | One complete instrumented native run |
| Full-market book mutation | 360 ns | 1.473 us | One complete native run; p99.9 2.876 us, p99.99 10.049 us |
| AAPL ITCH to order-ready | 421 ns | 2.214 us | Order-producing native events only |
| Full-market ITCH to order-ready | 681 ns | 2.555 us | Native; p99.9 6.242 us, p99.99 15.229 us |
| FULL durable admission | 746.232 us | 7.446 ms | 10,000 Python risk/state/SQLite commits; p99.9 13.420 ms |
| FULL risk rejection | 17.513 us | 79.859 us | Same 10,000-case run, invalid quantity |
| Durable kill commit | 720.633 us | unavailable | Ten measurements; excludes cancellation |
| Integrated local tick to committed fill | 7.200 ms | 17.783 ms | 1,000 ticks, native book/strategy, Python/SQLite client+venue, OUCH/Soup and local pipes |
| Generic/copy physical RX to order TX publication | 3.807 us | 9.108 us | Earlier 84 timed order responses; p99 equals maximum, no durability |
| Physical wire / real exchange fill | NOT MEASURED | NOT MEASURED | No hardware timestamp/certified endpoint |

Native parsing p50 30 ns and BBO lookup 20 ns met their stretch targets. The
new AAPL <100 ns, full-market <250 ns and >2M/s full-day objectives did not.
No new AF_XDP <2 us measurement occurred. New native matching/cancel/replace,
resting/marketable limits, partial market remainder and duplicate rejection
cases each retain 100,000 samples and zero scenario correctness failures.
Matching computation excludes transport/persistence. An ingress-to-ACK trace
includes validation; a separate pure venue-validation interval is not measured.

Three hardened uninstrumented native full-market runs: 184.160, 188.030 and
190.484 s, median 1.429M records/s. These are complete EOF native runs, not the
capacity of the durable simulation. Nine final cached native load trials have
100,000 retained samples each; p99/p99.9/p99.99 and queue high-water are in CSV
and charts. CPU pinning does not remove scheduler/disk/thermal interference.

The initial state-copy optimization experiment reduced observed FULL admission
p50 from 2.596 ms to 745 us by bounding retained terminal orders at 16. Source
and sequential trial results are preserved; this is not a randomized causal
estimate. cProfile identifies commit, state copying and serialization costs.
perf stat/record, cache/TLB/cycle attribution and flamegraphs were unavailable
under current permissions. LTO/pooling/PGO are not relabeled as verified wins.

Metrics formatting alone: 1,000 samples, p50 6.813 us, p99 11.121 us; HTTP,
concurrent collectors and end-to-end telemetry overhead were not isolated.
Event.set barrier: one 5.230 us observation, not a stable quantile or full kill
latency. Runtime/native scope, warmup, timers, retained sample counts and
unsupported tails remain explicit. No percentile subtraction or RTT halving.

The control soak's 80.837 ms queue-inclusive p99 / 2446.243 ms p99.9 demonstrates
scheduling/queue tails. It is a safety pass with its 16/s delivery criterion,
not an institutional latency-SLO pass. Integrated-soak data are in the machine
archive; 24-hour memory/leak stability is NOT TESTED.
