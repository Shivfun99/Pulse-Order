> Historical report: retain its original workload/date. Current native results and completed final soak are in [benchmark results](performance/BENCHMARK_RESULTS.md); use the [documentation index](README.md) for current guidance.

# Project review

Historical ITCH replay and a local exchange have since been added. The [replay guide](NASDAQ_REPLAY.md) describes order reconstruction and timing; the [exchange guide](LOCAL_EXCHANGE.md) covers acceptance, fills, cancels and pending exposure. The review below records the initial cleanup and its verification. This initial review predates native paced queues and financial accounting; live venue connectivity remains unverified.

Pulse Order has a compact, understandable core. Its strongest engineering choices are predictable storage, fixed packet fields, integer prices and a single-core processing loop. The DPDK apps exercise a complete decode-to-order path, and the existing scenario tests check outcomes rather than just successful packet transport.

## How the code fits together

| Component | Responsibility |
|---|---|
| `wire/` | Encode and validate a 16-byte protocol header and 32-byte payload inside a 62-byte Ethernet frame |
| `FixedL2Book` | Keep five bid and five ask levels, apply updates and find best prices |
| `ImbalanceStrategy` | Compare total visible bid/ask quantities and select an order side |
| `RiskGuard` | Check order size, position, notional, outstanding count and a kill switch |
| `OrderManager` | Track client orders and reconcile reports with filled/pending exposure |
| `LocalExchange` | Schedule simulated acceptance, rejection, fills and cancel responses |
| `TradingEngine` | Apply an update, evaluate strategy/risk and queue an order in fixed storage |
| `EngineWireAdapter` | Translate between wire messages and engine types |
| `VirtualLink` | Own Ring PMD ports, rings and packet pool for scenarios and benchmarks |
| AF_PACKET apps | Run the engine and a validating raw-socket peer across a private veth pair |

The core is header-only. The old `src/dpdk/` files were empty placeholders rather than a second implementation.

## Cleanup performed

- Removed 42 committed CMake/Ninja artifacts and compiled binaries, the standalone hello binary and a tracked machine-specific editor configuration.
- Removed 33 empty source, header, test, document and script placeholders. Empty test filenames did not represent test coverage.
- Removed the unused 612-line Ring PMD demo. The built scenario validator covers the real engine's NO_SIGNAL, BUY, SELL, risk-rejected and invalid-frame outcomes.
- Combined the two Ring PMD link implementations. Port creation/start state is tracked separately so partial initialization can be cleaned up.
- Shared benchmark configuration, event counts, synthetic messages, book seeding and percentile printing. The timed processing boundaries remain in the individual benchmark apps.
- Replaced development-phase output labels with application names.
- Replaced repeated README/details text and a stale run-guide reference with a concise README and a runnable benchmark guide. The old V2 pointer is retained in the roadmap.
- Corrected the historical results tables against the committed logs.
- Added a runner that builds, checks correctness, selects engine CPUs, runs each latency benchmark and saves logs with environment details. New logs are ignored; historical evidence is retained.
- Added tests for percentile ranking, cycle conversion, recorder capacity and empty/single-sample cases.

## Limits that still matter

This is a synthetic packet-processing benchmark, with several deliberate simplifications:

- **Book semantics:** add and modify both replace a fixed level. There is no exchange-specific level shifting, sequence-gap recovery or multi-symbol state.
- **Risk accounting:** submission reserves buy/sell exposure; only fills change position. The local exchange handles rejection, partial fills and cancel races. Its quote-liquidity model does not establish historical queue priority or profitability; cash, P&L and continuous mark-to-market remain outside scope.
- **Input/configuration assumptions:** runtime strategy/risk settings are not validated as production configuration. There is no broad fuzz coverage for extreme values or stateful feed recovery.
- **Outbound failure handling:** failed TX ends a benchmark; there is no venue recovery or order reconciliation.
- **Workload:** the Ring PMD generator is in-process; AF_PACKET sends one trigger at a time. Neither establishes sustained throughput, queueing under bursts or physical wire latency.
- **Timing:** reported intervals contain timer overhead and application processing after RX returns. CPU scheduling and software versions affect results.

Historical logs record the earlier benchmark implementation. Current order lifecycle tracking changes the workload; fresh measurements are required for current performance claims.

## Verification

The cleanup was verified with GCC 15.2, DPDK 25.11.3 and a Release build:

- All nine tests passed in the DPDK build.
- All eight core tests passed with DPDK and benchmarks disabled.
- Ring PMD baseline and NO_SIGNAL/BUY/SELL benchmarks passed on CPUs 0 and 2, with one million measured samples per path and zero failures.
- All AF_PACKET binaries compiled. The AF_PACKET runner reached sudo authentication, but this session had no interactive sudo authentication, so a fresh AF_PACKET latency run was not completed here.

The [run guide](BENCHMARKS.md) includes the command to exercise both transports from a terminal.
