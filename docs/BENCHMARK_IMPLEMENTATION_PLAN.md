> Historical report: retain its original workload/date. Current native results and completed final soak are in [benchmark results](performance/BENCHMARK_RESULTS.md); use the [documentation index](README.md) for current guidance.

# Complete benchmark implementation plan

This work extends the existing engine without replacing the earlier replay,
simulator, DPDK tools or uncommitted AF_XDP work. Production readiness is an
objective, not an established property of a local benchmark.

## Audit findings before implementation

- Existing ITCH streaming reader validates framing. The single-symbol adapter
  reconstructs displayed liquidity for A/F/E/C/X/D/U with integer prices and
  quantities, but combines decoding, mutation and top-five extraction. It does
  not maintain historical FIFO links, trading-action state or multiple symbols.
- The five-level engine, imbalance strategy, client order lifecycle, exposure
  reservations, binary order encoding and delayed local exchange are implemented
  and tested. The local exchange consumes finite historical quote snapshots; it
  is not an independent price-time matching venue and has no market/replace API.
- Existing packet benchmarks exclude polling and queue residence. The physical
  AF_XDP workload is an echo, not a trading pipeline. Its verified 601 ns median
  is RX-descriptor processing to TX-ring publication, not tick-to-trade.
- The 8,251,407,909-byte local recording was previously described as October 30,
  2019; the new requirement names December 30. Date/provenance must be verified
  separately from framing and clock-of-day fields. Do not overwrite the input.
- Hardware: Ryzen 7 7445HS, 6 cores/12 threads, one NUMA node, 16 MiB shared L3,
  about 14 GiB RAM, 34 GiB free on the project filesystem. Governor is powersave;
  turbo remains enabled. perf_event_paranoid is 4. No privileged tuning applied.
- RTL8168/r8169 has verified generic/copy AF_XDP only. Firmware blocks protected
  VFIO ownership. Driver binding, IOMMU settings and boot configuration stay intact.
- Reconstruction allocates unordered-map nodes and tree price levels. Instrument
  these costs before considering allocator/data-layout changes. The engine's
  fixed arrays avoid locks and per-decision allocation.

## Execution sequence

1. Establish existing build/test baseline and dataset checksum; inspect official
   archive metadata, session markers and all records. Preserve provenance limits.
2. Add a validated decoded-event API, full-market historical books, explicit
   trading state and observable FIFO priority. Compare to a separate reference
   implementation in deterministic and randomized tests.
3. Add bounded statistical recording, isolated stage timing, actual order/no-order
   pipeline timing and full-day single/full-market runs with explicit coverage.
4. Add a standalone matching venue for market/limit, cancel and replacement, and
   measure computation separately from configured/transport delay.
5. Implement paced/burst replay and bounded queues with intended arrival times,
   drops/backpressure and queue-inclusive latency; exercise the requested rate
   ladder and repeat independent runs.
6. Add a unified runner and timestamped JSON/CSV/raw evidence, environment and
   correctness/profiling reports. Record missing permissions rather than bypassing
   them. Run sanitizers separately from optimized measurements.
7. Extend AF_XDP with an actual engine receive/decision/encode path and sequence
   handling, preserving selective filtering and automatic BPF-link cleanup.
8. Profile and compare justified incremental optimizations. Generate charts and
   final report, update README only with completed measurements, and list all
   remaining hardware, data provenance or correctness limitations.

Full-file runs must reach EOF or explicitly report their stopping point. Prefix
or synthetic stress tests never substitute for full-day historical validation.
Large downloads and privileged network runs require the appropriate approval or
interactive terminal authentication. Other authorized work continues meanwhile.

## Executed outcome

- Full input validated to EOF for AAPL and all 8,906 symbols; independent full
  reference runs completed, including 264 full-market comparisons.
- Five AAPL allocator pairs, one full-market allocator pair, five full-market
  uninstrumented days, independent component/matching/cache runs, both symbol
  scopes' rate ladders and five sustained 20M-event streaming trials completed.
- Actual ITCH packet-engine processing and duplicate suppression passed without
  network privileges; generic/copy AF_XDP engine and owned-veth commands are
  implemented. Earlier automated attempts were blocked by sudo authentication.
  A later user-executed physical generic/copy engine run passed: 1,000 messages,
  88 orders, 3.807 µs median RX-descriptor-to-order-TX interval. Its saved native
  and peer data pass offline revalidation. Veth and physical-wire timing remain
  unmeasured; prior echo measurements retain their original scope.
- Release 26/26, DPDK 27/27 and ASan/UBSan 26/26 CTests passed; ThreadSanitizer
  queue and real-data load passed. Leak detection was disabled in ASan runs.
- gprof and disassembly were collected; perf counters were denied by existing
  system permissions. Pooling reduced allocation calls without a consistent
  latency improvement and remains optional.
- A further 90 cached rate trials delivered 23 million events with zero drops or
  gaps, at least 100,000 samples per normal trial, and published p99/p99.9/p99.99
  with variation and delivery counters for both symbol scopes. Overload tails
  increased; no production tail bound is claimed.
- Reports, canonical CSV/JSON, environment, correctness logs and SVG charts are
  retained under `results/2026-12-19/`; bounded raw samples and source snapshots
  remain in the ignored local suite directories.

See [the measured report](COMPLETE_BENCHMARK_REPORT.md) for values, coverage,
repetition limits, saturation/queueing evidence and reproduction commands.
