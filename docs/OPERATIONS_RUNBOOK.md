# Local operations runbook

## Validate before starting

```bash
./scripts/production_validate.sh --profile quick --cpu 0 --producer-cpu 1
```

The quick profile is a smoke check, not full-day/soak evidence. Standard/full
profiles and supported options are shown by `--help`. They create a new timestamped
folder and refuse overwriting previous evidence.

Focused, independently executable profiles are also available:

```bash
./scripts/production_validate.sh --profile native-performance --cpu 2
./scripts/production_validate.sh --profile durable-performance --cpu 4
./scripts/production_validate.sh --profile protocol
./scripts/production_validate.sh --profile recovery
./scripts/production_validate.sh --profile fault-injection
./scripts/production_validate.sh --profile fuzz --fuzz-seconds 300 --cpu 3
```

All build by default; `--skip-build` uses an existing `build-production` build.
Durable performance includes instrumented and uninstrumented simulation plus
isolated journal and snapshot tests. A fuzz duration applies to **each** of the
two native targets. Sanitizer, full historical and long control-soak stages retain
the existing implemented options, rather than implying a complete native 24h
profile:

```bash
./scripts/production_validate.sh --profile quick --sanitizers all
./scripts/production_validate.sh --profile standard --historical full \
  --dataset Data/nasdaq_full.bin --soak-seconds 0 --sanitizers none
./scripts/production_validate.sh --profile standard --historical none \
  --soak-seconds 86400 --soak-rate 1
```

The last command schedules the established **control-layer** soak and may stop
at resource ceilings. It has not been run for 24h and does not establish a complete
native production soak. The integrated transcript still caps at 7,500 ticks;
rotation/compaction and complete native migration remain open work.
Unix-socket/LeakSan checks may need execution outside a restrictive development
sandbox, without root privileges. Inspect failures; never suppress sanitizer errors.

If a benchmark stops on stale data after a fill, treat the remaining position as
real simulation state. Inspect `accounts`, submitted/executed counts and the
preserved journal. The harness halts further admission and does not invent a
hedge, relax staleness or reuse the failed run's directory.

## Start local controls

Copy `config/production/simulation.json` to an owner-readable file and set absolute
`state_directory` and `control_socket` paths inside your private workspace.
Then run from the repository:

```bash
cd scripts
python3 -B -m production.operations --config /absolute/path/simulation.json
```

Startup remains gated. The daemon exposes controls/metrics for the local ledger;
it does not start live trading or automatically wire an exchange simulator.
The tested end-to-end native simulation is exercised by `NativeIntegration` and
`TradingSession`/`Gateway` library APIs. systemd deployment in
`config/production/pulse-order.service` is an example, not installed automatically.
It assumes a dedicated account and copies under /opt and /etc.

## Health and emergency stop

Using the configured private socket:

```bash
curl --unix-socket /absolute/state/control.sock http://localhost/livez
curl --unix-socket /absolute/state/control.sock http://localhost/readyz
curl --unix-socket /absolute/state/control.sock http://localhost/metrics
curl --unix-socket /absolute/state/control.sock -H 'Content-Type: application/json' \
  -d '{"op":"kill","reason":"operator"}' http://localhost/control
```

The owner UID is the authorization boundary. A kill blocks admission and marks
unresolved liabilities for cancellation; the controls-only daemon has no attached
venue and cannot claim those cancels were sent. With `Gateway`, call `kill()` and
inspect returned unresolved IDs. Never equate a kill flag with confirmed zero
exchange exposure. SIGINT stops the example daemon after a durable kill record.

## Recovery and overload

Preserve original files. Inspect /state and journal integrity. Restore a validated
snapshot into a new private directory only; replay the venue's sequenced execution
history, bootstrap valid market state, reconcile all open orders and positions,
then explicitly rearm through the owner endpoint. No blind resend or automatic
rearm is supported. A session/gap conflict, unknown order or persistence failure
requires investigation, not toggling the gate until it appears ready.

Resource ceilings halt or reject safely. Do not delete execution identities or
increase limits to hide an accounting mismatch. Back up complete SQLite state
through the snapshot API; copying a live .sqlite3 file without its WAL is unsafe.
Native full historical regression, durable control benchmarks and local network
probes have separate scopes. Do not run multiple performance suites concurrently
when seeking a controlled comparison.
