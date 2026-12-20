# Final local production-oriented validation

Local checklist: **24 → 79/100**. Actual live deployment: **blocked**.
This is an engineering checklist with explicit untested requirements, not an
independent audit, exchange certification or production approval.

See the [readiness report](../../../../docs/PRODUCTION_READINESS_REPORT.md),
[audit](../../../../docs/PRODUCTION_READINESS_AUDIT.md),
[benchmark report](../../../../docs/PRODUCTION_BENCHMARK_REPORT.md) and
[progress/remaining work](../../../../docs/PRODUCTION_PROGRESS.md).

| Evidence | File |
|---|---|
| Weights, acceptance criteria, tests and gaps | [production_readiness.json](production_readiness.json) |
| PASS/PARTIAL/BLOCKED/NOT TESTED gates | [acceptance_gates.json](acceptance_gates.json) |
| Native, durable and integrated timing scopes | [benchmark_summary.json](benchmark_summary.json), [latency.csv](latency.csv) |
| Native full-day and cached-load delivery counts | [throughput.csv](throughput.csv) |
| Native matching cases and durable local execution | [exchange_execution_latency.csv](exchange_execution_latency.csv) |
| Final 40 production tests | [test_results.json](test_results.json) |
| Financial safety and independent reference | [risk_validation_results.json](risk_validation_results.json), [financial_reference_test.json](financial_reference_test.json) |
| Crash/feed/snapshot recovery | [recovery_results.json](recovery_results.json) |
| Local shared-storage takeover | [failover_results.json](failover_results.json) |
| Tested and untested fault scenarios | [fault_injection_results.json](fault_injection_results.json) |
| Sanitizers and fuzzing | [sanitizer_results.json](sanitizer_results.json), [fuzzing_results.json](fuzzing_results.json) |
| Both final 15-minute soaks | [soak_test_results.json](soak_test_results.json) |
| Final trading-source/binary identity | [soak_source_verification.json](soak_source_verification.json), [historical_binary_identity.json](historical_binary_identity.json) |
| Dataset identity, hardware and software | [dataset_identity.json](dataset_identity.json), [environment.txt](environment.txt), [sbom.cdx.json](sbom.cdx.json) |
| Hardening and unavailable CVE scan | [security_hardening.json](security_hardening.json), [dependency_scan.json](dependency_scan.json) |
| Interpretation of performance differences | [performance_regression_report.md](performance_regression_report.md) |

`evidence/` contains compact original logs, source manifests, counts and CSVs.
The native/sanitized validation stage ran 39 production tests; an additional
3,000-order independent accounting test was then included in a full 40-test pass.
Both records are preserved. Sanitized native integration has seven tests.
Raw databases, native executables, full latency reservoirs and the Nasdaq
recording remain in ignored local storage and are not duplicated here.

The final control and integrated soaks use the exact trading-source versions
checked in `soak_source_verification.json`. Reporter/docs-only changes afterward
do not alter that trading path. Source manifests distinguish stages. The earlier
`../verified` directory is an intermediate report; this folder is the final one.

Safety/delivery passed. Low production latency did not: integrated-soak
committed-fill p99 was 94.139 ms and queue-inclusive p99 was 3.222 s. The simulator
submission limit is 10,000/s; the control soak uses 100/s. See
[soak_environment.json](soak_environment.json) for configuration and RSS scope.
No 1h/6h/24h/72h stability, wire latency or actual Nasdaq execution is established.

```bash
./scripts/production_validate.sh --profile full --dataset Data/nasdaq_full.bin \
  --cpu 0 --producer-cpu 1 --repetitions 3 --soak-rate 16 \
  --integrated-soak-seconds 900 --integrated-soak-rate 4
```

Run from the repository root. A quick smoke uses `--profile quick` instead.
Fresh output directories preserve previous results. Source/evidence input paths
for this assembled report are recorded in `evidence_sources.json`.
