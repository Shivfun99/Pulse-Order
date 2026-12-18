# Retained measurements: 18 December 2026

The packet logs are unchanged copies from the local `20261218_114101_35244` suite. The command was the all-path benchmark runner with engine CPU 0. `environment.txt` records the machine/software details; `tests.txt` records 14 passing tests. Both Ring PMD and AF_PACKET logs include the new client order lifecycle implementation. No physical NIC was used.

| File | Evidence |
|---|---|
| `ring_latency_cpu0.txt` | Virtual BUY baseline, one million measured events |
| `ring_regime_cpu0.txt` | Virtual NO_SIGNAL / BUY / SELL, one million measured events each |
| `afpacket_latency_cpu0.txt` | Kernel-backed veth BUY engine timing, one million measured orders |
| `afpacket_generator_cpu0.txt` | Peer validation of all one million measured returned orders |
| `environment.txt` | Timestamp, CPU, kernel, compiler, DPDK and affinity information |
| `tests.txt` | Correctness test suite output |
| `itch_aapl_exchange_full.txt` | Separate full-file AAPL replay with local exchange simulation |

The ITCH log was copied unchanged from `results/local/itch_aapl_exchange_full.txt`. It is a separate offline run, not part of the CPU 0 packet suite. Its exact CPU affinity and a dedicated environment capture were not recorded. The raw log predates the output-label clarification: its `Risk rejections` includes order-capacity admission failures, and `Active selected-symbol orders` means historical book orders rather than client orders. It records configured virtual exchange delays, not measured network response times.

The raw Nasdaq recording is excluded from Git. These logs preserve results for this implementation; they do not establish a repeatable latency guarantee. Measurement boundaries and the tables derived from them are in the root README.
