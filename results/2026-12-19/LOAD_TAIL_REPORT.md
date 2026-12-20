# Load latency tails: repeated historical workloads

Five independent trials at each of nine intended rates, on CPU 0/producer CPU 1.
Rates execute in ascending order within each repeat, rather than randomized.
Default allocator, actual ordered historical prefixes after regular-market open
and 10,000 post-open book warmup events. These are cached workload trials,
separate from full-day replay and the longer source-inclusive streaming runs.

Latency starts at the intended arrival and ends after the processing decision
and encoding when an order is produced. It includes producer lateness and queue
residence. Order/no-order outcomes are mixed; synthetic feedback is outside
this interval. Values below are medians of per-run percentiles, not percentiles
of merged samples. All units for latency are microseconds.

## AAPL

| Workload | Runs | Minimum retained | Median achieved /s | p99 µs | p99.9 µs | p99.99 µs | p99.99 range µs | Drops / invalidated | Peak queue |
|---|---:|---:|---:|---:|---:|---:|---|---:|---:|
| rate10000 | 5 | 100,000 | 10,000 | 3.041 | 12.326 | 140.679 | 126.669–171.474 | 0 / 0 | 3 |
| rate50000 | 5 | 100,000 | 49,998 | 2.452 | 7.257 | 27.424 | 24.904–38.072 | 0 / 0 | 3 |
| rate100000 | 5 | 100,000 | 99,991 | 2.469 | 9.330 | 36.782 | 28.402–153.077 | 0 / 0 | 24 |
| rate250000 | 5 | 100,000 | 249,936 | 2.549 | 8.737 | 33.193 | 30.564–53.076 | 0 / 0 | 22 |
| rate500000 | 5 | 100,000 | 499,742 | 2.606 | 13.885 | 34.111 | 31.061–109.099 | 0 / 0 | 63 |
| rate1000000 | 5 | 100,000 | 998,915 | 3.145 | 19.906 | 38.653 | 38.471–44.540 | 0 / 0 | 52 |
| rate2000000 | 5 | 131,072 | 1,997,070 | 1215.125 | 1245.318 | 1249.869 | 56.509–13302.838 | 0 / 0 | 8192 |
| rate5000000 | 5 | 131,072 | 1,764,620 | 181897.447 | 183194.309 | 183329.266 | 79738.483–191939.827 | 0 / 0 | 8192 |
| rate10000000 | 5 | 131,072 | 1,803,460 | 450471.637 | 454090.598 | 454452.411 | 415728.820–472033.069 | 0 / 0 | 8192 |
| burst64_backpressure | 1 | 100,000 | 3,153,280 | 21555.561 | 21690.601 | 21702.587 | 21702.587–21702.587 | 0 / 0 | 8192 |
| burst64_drop | 1 | 14,591 | 1,046,270 | 4128.547 | 4162.906 | — | — | 20552 / 64857 | 8192 |

Observed highest rate meeting >=99% average rate and queue below capacity in all five trials: 1,000,000/s. This diagnostic is not a production capacity guarantee.

[Per-trial CSV](tails_aapl_20261219/load_tail_latency.csv), [tail chart](tails_aapl_20261219/charts/tail_latency_vs_load.svg), [saved native counts](tails_aapl_20261219/).

## full_market

| Workload | Runs | Minimum retained | Median achieved /s | p99 µs | p99.9 µs | p99.99 µs | p99.99 range µs | Drops / invalidated | Peak queue |
|---|---:|---:|---:|---:|---:|---:|---|---:|---:|
| rate10000 | 5 | 100,000 | 10,000 | 5.856 | 16.845 | 124.675 | 13.006–147.283 | 0 / 0 | 4 |
| rate50000 | 5 | 100,000 | 49,998 | 4.553 | 8.920 | 22.620 | 15.402–65.632 | 0 / 0 | 10 |
| rate100000 | 5 | 100,000 | 99,991 | 4.243 | 8.817 | 48.242 | 24.433–115.396 | 0 / 0 | 20 |
| rate250000 | 5 | 100,000 | 249,936 | 4.892 | 13.135 | 100.656 | 17.060–219.474 | 0 / 0 | 63 |
| rate500000 | 5 | 100,000 | 499,728 | 6.494 | 15.400 | 24.693 | 19.748–192.964 | 0 / 0 | 101 |
| rate1000000 | 5 | 100,000 | 999,002 | 118.665 | 216.217 | 228.970 | 103.398–282.191 | 0 / 0 | 285 |
| rate2000000 | 5 | 131,072 | 1,384,010 | 44157.502 | 44449.079 | 44498.291 | 42379.168–46192.979 | 0 / 0 | 8192 |
| rate5000000 | 5 | 131,072 | 1,321,530 | 275417.969 | 278035.745 | 278323.490 | 263036.602–301099.585 | 0 / 0 | 8192 |
| rate10000000 | 5 | 131,072 | 1,199,010 | 727101.506 | 733376.775 | 733959.153 | 709397.346–764670.392 | 0 / 0 | 8192 |
| burst64_backpressure | 1 | 100,000 | 1,464,880 | 57825.636 | 58205.374 | 58258.438 | 58258.438–58258.438 | 0 / 0 | 8192 |
| burst64_drop | 1 | 9,731 | 828,915 | 7494.588 | — | — | — | 64540 / 25729 | 8192 |

Observed highest rate meeting >=99% average rate and queue below capacity in all five trials: 1,000,000/s. This diagnostic is not a production capacity guarantee.

[Per-trial CSV](tails_market_20261219/load_tail_latency.csv), [tail chart](tails_market_20261219/charts/tail_latency_vs_load.svg), [saved native counts](tails_market_20261219/).

## Interpretation and coverage

Each normal rate trial processes at least 100,000 events; samples above 131,072
use a deterministic uniform reservoir. p99.99 therefore rests on approximately
10–13 upper-tail retained observations: a measurable estimate, not a confidence
guarantee. The maximum and moments cover all observed intervals. Full statistics
for processing, queue residence and producer lateness are in the CSV files.

All 90 normal rate trials have offered = requested = processed, zero drops, zero
invalidated events and zero gaps. Backpressure preserves delivery while the
queue/backlog and queue-inclusive latency may grow. Burst drop tests are
explicitly lossy and suppress processing after a gap; their surviving-event
latency must not be used to claim lossless performance.

The 8192-entry queue and producer backlog peaks are sampled. A queue reaching
capacity identifies pressure; achieved average rate alone cannot establish
stable tails. This powersave/turbo laptop is not an isolated host, so scheduling,
source preparation and frequency can vary. The new AAPL trials use the default
allocator; the older short AAPL load suite used pooling and remains separate.

The rate trials replay cached prefixes. Source preparation, checksumming and
statistics export are outside the reported service interval. Longer source-
inclusive streaming and complete full-day runs are retained in the main report.

## Reproduce only this load study

```bash
./scripts/benchmark_all.sh --dataset Data/nasdaq_full.bin --full-market \
  --components load --repetitions 5 --stream-count 0 \
  --load-min-samples 100000 --cpu 0 --producer-cpu 1
```

Replace `--full-market` with `--symbol AAPL` for the other workload.
The normal default full suite uses the same sample floor; this command
selects only the load component. Raw samples and source snapshots remain
under the ignored local source-suite directories.
