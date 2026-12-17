# Historical benchmark results

This table transcribes the committed `results/level3/` logs. All values are in **nanoseconds**. Each processing distribution has 100,000 warmup events, 1,000,000 measured events and zero reported failures. Timer-read overhead is reported separately in the Ring PMD logs and has not been subtracted.

| Path | CPU | p50 (ns) | p95 (ns) | p99 (ns) | p99.9 (ns) | Source |
|---|---:|---:|---:|---:|---:|---|
| Ring BUY baseline | 0 | 97.489 | 242.388 | 502.804 | 705.796 | [log](../../results/level3/latency_cpu0.txt) |
| Ring BUY baseline | 2 | 182.292 | 275.775 | 565.572 | 806.624 | [log](../../results/level3/latency_cpu2.txt) |
| Ring NO_SIGNAL regime | 0 | 37.393 | 39.396 | 52.083 | 84.802 | [log](../../results/level3/regime_cpu0.txt) |
| Ring BUY regime | 0 | 88.141 | 221.020 | 473.424 | 700.454 | [log](../../results/level3/regime_cpu0.txt) |
| Ring SELL regime | 0 | 92.147 | 233.040 | 510.817 | 684.428 | [log](../../results/level3/regime_cpu0.txt) |
| Ring NO_SIGNAL regime | 2 | 37.393 | 44.071 | 56.757 | 116.186 | [log](../../results/level3/regime_cpu2.txt) |
| Ring BUY regime | 2 | 88.809 | 225.694 | 489.450 | 668.403 | [log](../../results/level3/regime_cpu2.txt) |
| Ring SELL regime | 2 | 156.918 | 311.165 | 594.284 | 1092.415 | [log](../../results/level3/regime_cpu2.txt) |
| AF_PACKET BUY | 0 | 1736.779 | 2594.151 | 3261.886 | 10542.201 | [log](../../results/level3/afpacket_latency_cpu0.txt) |
| AF_PACKET BUY | 2 | 1831.597 | 2902.644 | 7821.848 | 22061.298 | [log](../../results/level3/afpacket_latency_cpu2.txt) |

AF_PACKET's peer validation logs are available for [CPU 0](../../results/level3/generator_cpu0.txt) and [CPU 2](../../results/level3/generator_cpu2.txt). The short functional run is recorded in the [engine](../../results/level3/afpacket_engine_fixed.txt) and [generator](../../results/level3/afpacket_generator_fixed.txt) logs.

## Measurement scope

The BUY/SELL paths start after RX returns a packet and end when TX accepts the order. NO_SIGNAL stops at the engine decision. These runs use fixed 62-byte frames and a single synthetic instrument. AF_PACKET runs over a Linux veth pair with a peer that waits for each order before sending the next trigger.

The logs identify DPDK 25.11.0, CPU affinity and TSC frequency. They do not contain enough machine/tuning metadata to establish a controlled performance comparison with new runs. No physical NIC, exchange connection or hardware timestamping is involved.

Earlier prose quoted different Ring PMD figures (110.844 ns p50 / 552.217 ns p99 on CPU 0). Those values are not present in the checked-in baseline logs; the table above uses the available raw evidence. The original logs have been preserved.

Use the [benchmark runner](../BENCHMARKS.md) to collect fresh results and environment details under `results/local/`.
