# Production readiness audit

Verified local checklist: **79/100**, initial **24/100**. This is a repository-specific acceptance checklist, not independent certification. Blocked/unverified requirements retain their weight. No production-ready designation.

[Machine rubric, evidence and criteria](../results/production/2026-12-19/final/production_readiness.json) · [Acceptance gates](../results/production/2026-12-19/final/acceptance_gates.json)

| Category | Weight | Initial | Verified |
|---|---:|---:|---:|
| market_data | 12 | 3 | 10 |
| oms | 12 | 3 | 9 |
| risk | 15 | 3 | 12 |
| persistence | 12 | 0 | 10 |
| availability | 10 | 0 | 7 |
| performance | 10 | 6 | 8 |
| testing | 12 | 6 | 11 |
| security | 7 | 1 | 5 |
| operations | 5 | 0 | 3 |
| reproducibility | 5 | 2 | 4 |

| Requirement | Status | Source/test | Remaining gap |
|---|---|---|---|
| Full historical ITCH decode and independent book reconstruction | VERIFIED: 3/3 | include/pulsebook/replay/itch_decoder.hpp, include/pulsebook/replay/reference_book.hpp | Full Python durable all-market historical mode remains untested. |
| Bounded A/B deduplication, gap buffering and feed-state gates | VERIFIED: 3/3 | scripts/production/feed.py, test_seeded_fault_arbitration, test_full_reorder_window_accepts_the_gap_repair | Verified only for the stated local acceptance criterion. |
| Staleness and session/recovery halt controls | VERIFIED: 2/2 | scripts/production/feed.py, scripts/production/session.py, test_bounded_reorder_stale_reset_and_end, test_complete_itch_to_simulated_fill | Verified only for the stated local acceptance criterion. |
| Nonempty native book plus financial bundle recovery with reference validation | VERIFIED: 2/2 | include/pulsebook/replay/book_checkpoint.hpp, scripts/production/recovery.py, test_durable_local_venue_and_complete_bundle_recovery | Verified only for the stated local acceptance criterion. |
| Complete feed recovery service with authenticated external conformance | PARTIAL: 0/2 | scripts/production/protocols.py | Local retransmission request API only; real multicast/retransmission/snapshot service and exchange certification absent. |
| Price-time matching differential validation | VERIFIED: 3/3 | tests/test_price_time_exchange.cpp | Verified only for the stated local acceptance criterion. |
| Early fills, late ACK, duplicates and cancel/replace races | VERIFIED: 3/3 | scripts/production/runtime.py, test_fill_before_ack_cancel_race_duplicate, test_full_fill_does_not_release_pending_replacement_liability | Verified only for the stated local acceptance criterion. |
| Independent cash/position model, fixed-point cost and realized PnL | VERIFIED: 3/3 | scripts/production/runtime.py, test_independent_cash_position_reference_randomized, test_price_cost_pnl_crossing_and_rounding | Verified only for the stated local acceptance criterion. |
| Complete exchange order lifecycle over supported wire protocol | PARTIAL: 0/3 | scripts/production/local_exchange.py | OUCH cancel/replace/modify variants, corrections/busts, auctions and full external reconciliation not complete; wire subset only. |
| Native order quantity/value/position/outstanding checks | VERIFIED: 3/3 | include/pulsebook/risk/risk_guard.hpp | Verified only for the stated local acceptance criterion. |
| Atomic concurrent portfolio reservations | VERIFIED: 3/3 | scripts/production/runtime.py, test_concurrent_global_position_reservation, test_collars_overflow_strategy_and_self_trade | Verified only for the stated local acceptance criterion. |
| Kill barrier, cancellation tracking and explicit rearm | VERIFIED: 3/3 | scripts/production/gateway.py, scripts/production/runtime.py, test_kill_barrier_precedes_journal_lock_wait, test_gateway_native_fills_cancels_kill_and_symbol_isolation | Verified only for the stated local acceptance criterion. |
| Checked accounting, daily loss, rate/collar and stale gates | VERIFIED: 3/3 | scripts/production/runtime.py, test_daily_loss_and_rate_limits_fail_closed, test_stale_market_state_kill_and_explicit_rearm | Verified only for the stated local acceptance criterion. |
| Complete instrument/strategy/session/global risk hierarchy independently reviewed | PARTIAL: 0/3 | scripts/production/runtime.py | Strategy gross limit is implemented; complete strategy/session position/net hierarchy, fees/FX and independent financial review remain incomplete. |
| Versioned checksummed transactional journal with explicit commit policy | VERIFIED: 4/4 | scripts/production/runtime.py, test_journal_corruption_and_resource_fail_closed, test_actual_sqlite_capacity_error_rolls_back_and_halts | Verified only for the stated local acceptance criterion. |
| Atomic validated client/venue/book snapshots and deterministic replay | VERIFIED: 3/3 | scripts/production/recovery.py, test_snapshot_restore_deterministic_replay_and_corruption, test_durable_local_venue_and_complete_bundle_recovery | Verified only for the stated local acceptance criterion. |
| Real process crash recovery and lost-ACK replay without resend | VERIFIED: 3/3 | scripts/production/worker.py, scripts/production/gateway.py, test_crashes_at_lifecycle_boundaries, test_lost_ack_fill_replayed_from_durable_venue_without_resend | Verified only for the stated local acceptance criterion. |
| Power-loss and independent-storage disaster recovery | PARTIAL: 0/2 | scripts/production/runtime.py | SIGKILL is not power removal; storage firmware/fsync behavior, disk loss and separate-host recovery unverified. |
| Process fencing and ambiguous takeover remains gated | VERIFIED: 3/3 | scripts/production/ha.py, scripts/production/gateway.py, test_real_process_fencing_crash_and_controlled_takeover, test_close_keeps_fence_until_inflight_route_finishes | Verified only for the stated local acceptance criterion. |
| Bounded event replica detects corruption and source identity changes | VERIFIED: 2/2 | scripts/production/ha.py, test_replication_corruption_and_directory_replacement_halt | Verified only for the stated local acceptance criterion. |
| Caught-up shared-storage takeover denies delayed live primary | VERIFIED: 2/2 | scripts/production/ha.py, test_replication_delayed_heartbeat_and_fenced_takeover | Verified only for the stated local acceptance criterion. |
| Multi-host partition-safe replication/quorum and repeated disaster exercises | PARTIAL: 0/3 | scripts/production/ha.py | Local OS flock/shared disk only; no multi-host consensus or independent failure domain. |
| Credible isolated timing boundaries and preserved native baseline | VERIFIED: 3/3 | include/pulsebook/bench/statistics.hpp | Verified only for the stated local acceptance criterion. |
| Native open-loop load, tail quantiles and explicit overload delivery accounting | VERIFIED: 3/3 | apps/pulsebook_load_benchmark.cpp | Verified only for the stated local acceptance criterion. |
| Durable admission and actual integrated local tick-to-fill measured separately | VERIFIED: 2/2 | scripts/production/validation.py, scripts/production/integrated.py | Verified only for the stated local acceptance criterion. |
| Production safeguards meet sustained latency SLO and allocation objectives | PARTIAL: 0/2 | scripts/production/runtime.py | Durable Python/pipes/SQLite path is millisecond scale; no full-production million/s or zero-allocation claim. Full tails include scheduling stalls. |
| Native unit and integration regressions | VERIFIED: 2/2 | tests | Verified only for the stated local acceptance criterion. |
| ASan/UBSan/LeakSan and SPSC TSan checks | VERIFIED: 2/2 | CMakePresets.json | Verified only for the stated local acceptance criterion. |
| Seeded parser mutation and coverage-guided native decoder/checkpoint fuzzing | VERIFIED: 2/2 | tests/fuzz_itch_decoder.cpp, scripts/production/validation.py | Verified only for the stated local acceptance criterion. |
| Isolated crash/quota/corruption and concurrency fault checks | VERIFIED: 2/2 | tests/test_production.py, test_actual_sqlite_capacity_error_rolls_back_and_halts, test_crashes_at_lifecycle_boundaries | Verified only for the stated local acceptance criterion. |
| Independent order book, matching and accounting reference models | VERIFIED: 2/2 | tests/test_price_time_exchange.cpp, tests/test_production.py, test_independent_cash_position_reference_randomized | Verified only for the stated local acceptance criterion. |
| At least 15 minutes of integrated durable ITCH-to-fill soak | VERIFIED: 1/1 | scripts/production/integrated.py | Verified only for the stated local acceptance criterion. |
| 24-hour safety/leak/failover soak across production workloads | PARTIAL: 0/1 | scripts/production/validation.py | 1h/6h/24h/72h not executed; integrated transcript rotation beyond 7,500 ticks not implemented. |
| Release stack/fortify/linker hardening verified in build artifacts | VERIFIED: 2/2 | CMakeLists.txt | Verified only for the stated local acceptance criterion. |
| Owner-authenticated private Unix controls and live-mode denial | VERIFIED: 2/2 | scripts/production/operations.py, test_owner_authenticated_unix_health_and_controls, test_configuration_rejects_live_and_unknown_limits | Verified only for the stated local acceptance criterion. |
| Bounded protocol/native inputs and secure private persistence | VERIFIED: 1/1 | scripts/production/protocols.py, scripts/production/runtime.py, test_soup_fragmentation_concatenation_and_bounds, test_fencing_and_configuration_integrity | Verified only for the stated local acceptance criterion. |
| Dependency vulnerability scan, deployment and independent security review | PARTIAL: 0/2 | docs/SECURITY.md | Inventory is not a vulnerability scan. No external security/compliance approval, no installed service validation. |
| Owner health, readiness and metrics exercised | VERIFIED: 2/2 | scripts/production/operations.py, test_owner_authenticated_unix_health_and_controls | Verified only for the stated local acceptance criterion. |
| Observability overhead measured | VERIFIED: 1/1 | scripts/production/validation_extra.py | Verified only for the stated local acceptance criterion. |
| Installed least-privilege deployment and monitoring exercised | PARTIAL: 0/1 | config/production | systemd/Grafana/Prometheus examples not installed or operationally certified. |
| Operator disaster and emergency procedures independently drilled | PARTIAL: 0/1 | docs/OPERATIONS_RUNBOOK.md | Automated local checks do not replace human on-call disaster exercises. |
| Preserved single-command historical benchmarks and dataset identity | VERIFIED: 2/2 | scripts/benchmark_all.sh | Verified only for the stated local acceptance criterion. |
| Unified build/test/fault/fuzz/load CLI with source manifests | VERIFIED: 2/2 | scripts/production_validate.py | Verified only for the stated local acceptance criterion. |
| Entire safeguarded full-market production configuration reproducible and certified | PARTIAL: 0/1 | docs/PRODUCTION_READINESS_REPORT.md | 268M native replay and durable local simulation are distinct; not every native event has durable OMS processing. |

HARDWARE BLOCKED: protected VFIO/DPDK on this NIC; native XDP/zero-copy and hardware timestamps not verified. EXTERNAL INFRASTRUCTURE BLOCKED: exchange credentials, official certification, independent security/financial/compliance review and operational approval. MISSING: complete OUCH routing, multi-host consensus and transcript rotation for unrestricted long-running integrated sessions. FAILED/INCOMPLETE: two early control soaks, preserved in evidence; neither counts as passed. IMPLEMENTED BUT UNVERIFIED: installed systemd/monitoring/CI execution.

Severity, exact acceptance criteria, tests and evidence are retained per machine-readable rubric row. Full production-oriented Python handling of all 268M historical records has not been executed; the full historical regression is the native C++ path.
