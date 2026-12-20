"""Evidence-derived local readiness checklist; unavailable evidence earns no points."""
from collections import defaultdict
import csv
from datetime import datetime,timezone
import json
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parents[2]


def load(path,default=None):
    return json.loads(Path(path).read_text()) if Path(path).is_file() else default


def write(path,value):Path(path).write_text(json.dumps(value,indent=2)+'\n')


def csv_write(path,rows):
    fields=list(dict.fromkeys(key for row in rows for key in row)) or ['status']
    with Path(path).open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)


def generate(output,summary,context=None):
    """Context paths are explicit; never select a conveniently passing latest run."""
    output=Path(output);context=context or {};output.mkdir(parents=True,exist_ok=True)
    tests=load(output/'test_results.json',{})
    if not tests and context.get('validation'):tests=load(Path(context['validation'])/'test_results.json',{})
    passed={x['test'].rsplit('.',1)[-1] for x in tests.get('tests',[]) if x['status']=='PASS'}
    def verified(*names):return all(name in passed for name in names)
    commands={x['name']:x for x in summary.get('commands',[])}
    def command_ok(*names):return all(name in commands and commands[name]['exit_code']==0 for name in names)
    historical=load(Path(context['historical'])/'summary.json',{}) if context.get('historical') else dict(runs=summary.get('historical',[]))
    history=historical.get('runs',[])
    full_history=bool(history) and all(x.get('counts',{}).get('complete_to_eof') and not x['counts'].get('error') for x in history)
    reference=full_history and any(x['counts'].get('reference_checks',0)>=264 for x in history)
    control_soak=load(Path(context['control_soak'])/'soak_test_results.json',{}) if context.get('control_soak') else summary.get('soak',{})
    integrated_soak=load(Path(context['integrated_soak'])/'integrated_results.json',{}) if context.get('integrated_soak') else summary.get('integrated_soak',{})
    additional=Path(context['additional']) if context.get('additional') else None
    failover=load(additional/'failover_results.json',[]) if additional else []
    feed_recovery=load(additional/'feed_recovery_results.json',{}) if additional else {}
    observability=load(additional/'observability_results.json',{}) if additional else {}
    baseline=(ROOT/'results/2026-12-19/LOAD_TAIL_REPORT.md').is_file() and (ROOT/'results/2026-12-19/full_market_reference/counts.json').is_file()
    criteria=[]
    def add(category,points,name,baseline_pass,final_pass,source,test,gap=''):
        criteria.append(dict(category=category,weight=points,requirement=name,initial_points=points if baseline and baseline_pass else 0,
                             awarded_points=points if final_pass else 0,status='VERIFIED' if final_pass else 'PARTIAL',source_files=[x for x in source.split(',') if x],tests=[x for x in test.split(',') if x],
                             evidence=['test_results.json' if test else 'validation_summary.json'],remaining_gap=gap,severity='high' if not final_pass else 'normal',acceptance_criteria=name))
    add('market_data',3,'Full historical ITCH decode and independent book reconstruction',True,full_history and reference,'include/pulsebook/replay/itch_decoder.hpp,include/pulsebook/replay/reference_book.hpp','', 'Full Python durable all-market historical mode remains untested.')
    add('market_data',3,'Bounded A/B deduplication, gap buffering and feed-state gates',False,verified('test_seeded_fault_arbitration','test_full_reorder_window_accepts_the_gap_repair'),'scripts/production/feed.py','test_seeded_fault_arbitration,test_full_reorder_window_accepts_the_gap_repair')
    add('market_data',2,'Staleness and session/recovery halt controls',False,verified('test_bounded_reorder_stale_reset_and_end','test_complete_itch_to_simulated_fill'),'scripts/production/feed.py,scripts/production/session.py','test_bounded_reorder_stale_reset_and_end,test_complete_itch_to_simulated_fill')
    add('market_data',2,'Nonempty native book plus financial bundle recovery with reference validation',False,verified('test_durable_local_venue_and_complete_bundle_recovery'),'include/pulsebook/replay/book_checkpoint.hpp,scripts/production/recovery.py','test_durable_local_venue_and_complete_bundle_recovery')
    add('market_data',2,'Complete feed recovery service with authenticated external conformance',False,False,'scripts/production/protocols.py','', 'Local retransmission request API only; real multicast/retransmission/snapshot service and exchange certification absent.')
    add('oms',3,'Price-time matching differential validation',True,command_ok('core_tests'),'tests/test_price_time_exchange.cpp','')
    add('oms',3,'Early fills, late ACK, duplicates and cancel/replace races',False,verified('test_fill_before_ack_cancel_race_duplicate','test_full_fill_does_not_release_pending_replacement_liability'),'scripts/production/runtime.py','test_fill_before_ack_cancel_race_duplicate,test_full_fill_does_not_release_pending_replacement_liability')
    add('oms',3,'Independent cash/position model, fixed-point cost and realized PnL',False,verified('test_independent_cash_position_reference_randomized','test_price_cost_pnl_crossing_and_rounding'),'scripts/production/runtime.py','test_independent_cash_position_reference_randomized,test_price_cost_pnl_crossing_and_rounding')
    add('oms',3,'Complete exchange order lifecycle over supported wire protocol',False,False,'scripts/production/local_exchange.py','', 'OUCH cancel/replace/modify variants, corrections/busts, auctions and full external reconciliation not complete; wire subset only.')
    add('risk',3,'Native order quantity/value/position/outstanding checks',True,command_ok('core_tests'),'include/pulsebook/risk/risk_guard.hpp','')
    add('risk',3,'Atomic concurrent portfolio reservations',False,verified('test_concurrent_global_position_reservation','test_collars_overflow_strategy_and_self_trade'),'scripts/production/runtime.py','test_concurrent_global_position_reservation,test_collars_overflow_strategy_and_self_trade')
    add('risk',3,'Kill barrier, cancellation tracking and explicit rearm',False,verified('test_kill_barrier_precedes_journal_lock_wait','test_gateway_native_fills_cancels_kill_and_symbol_isolation'),'scripts/production/gateway.py,scripts/production/runtime.py','test_kill_barrier_precedes_journal_lock_wait,test_gateway_native_fills_cancels_kill_and_symbol_isolation')
    add('risk',3,'Checked accounting, daily loss, rate/collar and stale gates',False,verified('test_daily_loss_and_rate_limits_fail_closed','test_stale_market_state_kill_and_explicit_rearm'),'scripts/production/runtime.py','test_daily_loss_and_rate_limits_fail_closed,test_stale_market_state_kill_and_explicit_rearm')
    add('risk',3,'Complete instrument/strategy/session/global risk hierarchy independently reviewed',False,False,'scripts/production/runtime.py','', 'Strategy gross limit is implemented; complete strategy/session position/net hierarchy, fees/FX and independent financial review remain incomplete.')
    add('persistence',4,'Versioned checksummed transactional journal with explicit commit policy',False,verified('test_journal_corruption_and_resource_fail_closed','test_actual_sqlite_capacity_error_rolls_back_and_halts'),'scripts/production/runtime.py','test_journal_corruption_and_resource_fail_closed,test_actual_sqlite_capacity_error_rolls_back_and_halts')
    add('persistence',3,'Atomic validated client/venue/book snapshots and deterministic replay',False,verified('test_snapshot_restore_deterministic_replay_and_corruption','test_durable_local_venue_and_complete_bundle_recovery'),'scripts/production/recovery.py','test_snapshot_restore_deterministic_replay_and_corruption,test_durable_local_venue_and_complete_bundle_recovery')
    add('persistence',3,'Real process crash recovery and lost-ACK replay without resend',False,verified('test_crashes_at_lifecycle_boundaries','test_lost_ack_fill_replayed_from_durable_venue_without_resend'),'scripts/production/worker.py,scripts/production/gateway.py','test_crashes_at_lifecycle_boundaries,test_lost_ack_fill_replayed_from_durable_venue_without_resend')
    add('persistence',2,'Power-loss and independent-storage disaster recovery',False,False,'scripts/production/runtime.py','', 'SIGKILL is not power removal; storage firmware/fsync behavior, disk loss and separate-host recovery unverified.')
    add('availability',3,'Process fencing and ambiguous takeover remains gated',False,verified('test_real_process_fencing_crash_and_controlled_takeover','test_close_keeps_fence_until_inflight_route_finishes'),'scripts/production/ha.py,scripts/production/gateway.py','test_real_process_fencing_crash_and_controlled_takeover,test_close_keeps_fence_until_inflight_route_finishes')
    add('availability',2,'Bounded event replica detects corruption and source identity changes',False,verified('test_replication_corruption_and_directory_replacement_halt'),'scripts/production/ha.py','test_replication_corruption_and_directory_replacement_halt')
    add('availability',2,'Caught-up shared-storage takeover denies delayed live primary',False,verified('test_replication_delayed_heartbeat_and_fenced_takeover'),'scripts/production/ha.py','test_replication_delayed_heartbeat_and_fenced_takeover')
    add('availability',3,'Multi-host partition-safe replication/quorum and repeated disaster exercises',False,False,'scripts/production/ha.py','', 'Local OS flock/shared disk only; no multi-host consensus or independent failure domain.')
    add('performance',3,'Credible isolated timing boundaries and preserved native baseline',True,baseline and command_ok('core_tests'),'include/pulsebook/bench/statistics.hpp','')
    add('performance',3,'Native open-loop load, tail quantiles and explicit overload delivery accounting',True,bool(summary.get('load_trials')) and all(x['counts'].get('processed')==100000 and not x['counts'].get('drops') for x in summary['load_trials']),'apps/pulsebook_load_benchmark.cpp','')
    add('performance',2,'Durable admission and actual integrated local tick-to-fill measured separately',False,bool(summary.get('control_benchmark')) and summary.get('integrated',{}).get('status')=='PASS','scripts/production/validation.py,scripts/production/integrated.py','')
    add('performance',2,'Production safeguards meet sustained latency SLO and allocation objectives',False,False,'scripts/production/runtime.py','', 'Durable Python/pipes/SQLite path is millisecond scale; no full-production million/s or zero-allocation claim. Full tails include scheduling stalls.')
    add('testing',2,'Native unit and integration regressions',True,command_ok('core_tests'),'tests','')
    add('testing',2,'ASan/UBSan/LeakSan and SPSC TSan checks',True,command_ok('sanitizer_tests','sanitizer_native_integration','tsan_spsc'),'CMakePresets.json','')
    add('testing',2,'Seeded parser mutation and coverage-guided native decoder/checkpoint fuzzing',False,command_ok('native_fuzzer') and summary.get('fuzzing',{}).get('status')=='PASS','tests/fuzz_itch_decoder.cpp,scripts/production/validation.py','')
    add('testing',2,'Isolated crash/quota/corruption and concurrency fault checks',False,verified('test_actual_sqlite_capacity_error_rolls_back_and_halts','test_crashes_at_lifecycle_boundaries'),'tests/test_production.py','test_actual_sqlite_capacity_error_rolls_back_and_halts,test_crashes_at_lifecycle_boundaries')
    add('testing',2,'Independent order book, matching and accounting reference models',True,reference and verified('test_independent_cash_position_reference_randomized') and command_ok('core_tests'),'tests/test_price_time_exchange.cpp,tests/test_production.py','test_independent_cash_position_reference_randomized')
    add('testing',1,'At least 15 minutes of integrated durable ITCH-to-fill soak',False,integrated_soak.get('status')=='PASS' and integrated_soak.get('scheduled_span_seconds',0)>=900,'scripts/production/integrated.py','')
    add('testing',1,'24-hour safety/leak/failover soak across production workloads',False,False,'scripts/production/validation.py','', '1h/6h/24h/72h not executed; integrated transcript rotation beyond 7,500 ticks not implemented.')
    add('security',2,'Release stack/fortify/linker hardening verified in build artifacts',False,command_ok('configure','build') and 'PULSEBOOK_HARDENING=ON' in ' '.join(commands['configure']['command']),'CMakeLists.txt','')
    add('security',2,'Owner-authenticated private Unix controls and live-mode denial',False,verified('test_owner_authenticated_unix_health_and_controls','test_configuration_rejects_live_and_unknown_limits'),'scripts/production/operations.py','test_owner_authenticated_unix_health_and_controls,test_configuration_rejects_live_and_unknown_limits')
    add('security',1,'Bounded protocol/native inputs and secure private persistence',True,verified('test_soup_fragmentation_concatenation_and_bounds','test_fencing_and_configuration_integrity'),'scripts/production/protocols.py,scripts/production/runtime.py','test_soup_fragmentation_concatenation_and_bounds,test_fencing_and_configuration_integrity')
    add('security',2,'Dependency vulnerability scan, deployment and independent security review',False,False,'docs/SECURITY.md','', 'Inventory is not a vulnerability scan. No external security/compliance approval, no installed service validation.')
    add('operations',2,'Owner health, readiness and metrics exercised',False,verified('test_owner_authenticated_unix_health_and_controls'),'scripts/production/operations.py','test_owner_authenticated_unix_health_and_controls')
    add('operations',1,'Observability overhead measured',False,observability.get('status')=='PASS','scripts/production/validation_extra.py','')
    add('operations',1,'Installed least-privilege deployment and monitoring exercised',False,False,'config/production','', 'systemd/Grafana/Prometheus examples not installed or operationally certified.')
    add('operations',1,'Operator disaster and emergency procedures independently drilled',False,False,'docs/OPERATIONS_RUNBOOK.md','', 'Automated local checks do not replace human on-call disaster exercises.')
    add('reproducibility',2,'Preserved single-command historical benchmarks and dataset identity',True,baseline,'scripts/benchmark_all.sh','')
    add('reproducibility',2,'Unified build/test/fault/fuzz/load CLI with source manifests',False,summary.get('status')=='PASS','scripts/production_validate.py','')
    add('reproducibility',1,'Entire safeguarded full-market production configuration reproducible and certified',False,False,'docs/PRODUCTION_READINESS_REPORT.md','', '268M native replay and durable local simulation are distinct; not every native event has durable OMS processing.')
    categories=defaultdict(lambda:dict(weight=0,initial=0,verified=0))
    for row in criteria:
        item=categories[row['category']];item['weight']+=row['weight'];item['initial']+=row['initial_points'];item['verified']+=row['awarded_points']
    assert sum(v['weight'] for v in categories.values())==100
    readiness=dict(timestamp_utc=datetime.now(timezone.utc).isoformat(),initial_score=sum(v['initial'] for v in categories.values()),final_local_score=sum(v['verified'] for v in categories.values()),denominator=100,
                   interpretation='Repository-specific evidence checklist, not an audited probability, exchange certification or live deployment approval. Only entire verified subcriteria earn points; blocked requirements remain in denominator.',
                   local_assessment='PARTIAL: recoverable local simulation with critical production gaps',live_assessment='EXTERNAL INFRASTRUCTURE BLOCKED: no credentials/certification/compliance/independent review; no live routing',production_ready=False,categories=categories,criteria=criteria,context={k:str(v) for k,v in context.items()})
    write(output/'production_readiness.json',readiness)
    gates=[]
    def gate(name,status,reason,evidence):gates.append(dict(requirement=name,status=status,reason=reason,evidence=evidence,reproduction_command=summary.get('reproduction_command','./scripts/production_validate.sh --profile standard --dataset Data/nasdaq_full.bin')))
    gate('Full historical replay correctness','PASS' if full_history else 'NOT TESTED','Native replay only; safeguarded all-market Python mode remains untested.',str(context.get('historical','validation_summary.json')))
    gate('Independent reference validation','PASS' if reference else 'PARTIAL','Full book reference + native randomized matching + Python cash/position model; not exhaustive financial certification.','test_results.json')
    for name,test in [('Concurrent risk enforcement','test_concurrent_global_position_reservation'),('Verified kill switch','test_kill_barrier_precedes_journal_lock_wait'),('Stale market data protection','test_stale_market_state_kill_and_explicit_rearm'),('Sequence gap recovery','test_seeded_fault_arbitration'),('Duplicate and out-of-order handling','test_fill_before_ack_cancel_race_duplicate'),('Journal corruption handling','test_journal_corruption_and_resource_fail_closed'),('Snapshot corruption handling','test_snapshot_restore_deterministic_replay_and_corruption'),('No dual-active local submission','test_real_process_fencing_crash_and_controlled_takeover')]:gate(name,'PASS' if verified(test) else 'NOT TESTED','Verified local tested scope only.',test)
    for name,reason in [('Correct order lifecycle','Local subset tested; complete OUCH lifecycle missing.'),('Accurate financial accounting','Randomized cash/position and cost/PnL cases pass; fees/corrections/full review absent.'),('Deterministic crash recovery','SIGKILL/replay/bundle checks pass; power loss and disk loss untested.'),('Safe failover','Caught-up shared-disk takeover tested; no multi-host partition safety.'),('Bounded memory','Fixed limits and measured bounded-run RSS; 24h leaks/transcript rotation untested.'),('Bounded queues','Native fixed queues/feed reorder/transcript bounds tested; comprehensive OS pressure untested.'),('Safe overload behavior','Native backpressure/quota/risk halt tests pass; integrated 110/150/200% mixed scenarios not all executed.'),('Sustained-load latency','Native open-loop tails and local durable soaks; no institutional SLO demonstrated.'),('Operational metrics','Owner HTTP and metrics work; collectors/alerts not deployed.'),('Security hardening','Bounds/permissions/build flags implemented; independent review and CVE scan absent.'),('Reproducible deployment','Presets/CI/service examples; installed clean-host exercise not executed.'),('Long-duration soak evidence','15-minute runs only; 1h/6h/24h/72h not executed.'),('No unresolved critical production gaps','Complete external lifecycle/reconciliation and failure domains absent.')]:gate(name,'PARTIAL',reason,'production_readiness.json')
    gate('Applicable sanitizers','PASS' if command_ok('sanitizer_tests','sanitizer_native_integration','tsan_spsc') else 'NOT TESTED','Inspect command scope: SPSC plus candidate journal/snapshot when run; Python locks exercised by concurrency tests.','sanitizer_results.json')
    gate('Fuzz testing','PASS' if command_ok('native_fuzzer') else 'NOT TESTED','Native libFuzzer plus bounded Python mutation; no claim of exhaustive SQLite parser fuzzing.','fuzzing_results.json')
    gate('Fault injection','PASS' if summary.get('recovery') and all(r['status']=='PASS' for r in summary['recovery']) else 'NOT TESTED','Seven isolated crash boundaries; missing host memory/CPU-pressure/real network-partition campaigns remain in fault matrix.','fault_injection_results.json')
    gate('Native zero-copy / hardware timestamps','BLOCKED','Protected VFIO firmware blocker; only generic/copy was verified. No new hardware measurement.','docs/HARDWARE_LIMITATIONS.md')
    gate('Official exchange certification and live approval','BLOCKED','Authorized credentials, exchange environment, operational/compliance approvals and independent review are absent.','docs/EXCHANGE_CERTIFICATION_READINESS.md')
    gate('24-hour stability','NOT TESTED','Only the recorded 15-minute local runs completed.','soak_test_results.json')
    write(output/'acceptance_gates.json',gates)
    backend=summary.get('integrated',{}).get('backend','python_reference')
    write(output/'benchmark_summary.json',dict(control=summary.get('control_benchmark',[]),integrated=summary.get('integrated',{}),historical=history,scope_warning='Native integrated durability and isolated nanosecond components have different boundaries; Python control benchmarks remain independent reference measurements.',execution_backend=backend))
    write(output/'risk_validation_results.json',dict(status='PASS' if verified('test_concurrent_global_position_reservation','test_daily_loss_and_rate_limits_fail_closed') else 'NOT TESTED',tests=[x for x in tests.get('tests',[]) if '.RuntimeTests.' in x['test']],limitations='Hierarchy and independent review remain partial.'))
    write(output/'recovery_results.json',dict(crashes=summary.get('recovery',[]),feed=feed_recovery,bundle_tests=[x for x in tests.get('tests',[]) if any(s in x['test'] for s in ('bundle','lost_ack','snapshot','restart'))]))
    write(output/'failover_results.json',dict(measurements=failover,tests=[x for x in tests.get('tests',[]) if any(s in x['test'] for s in ('StandbyTests','fencing_crash'))],multi_host='NOT TESTED'))
    fault_matrix=[dict(scenario=x['scenario'],status=x['status'],evidence='recovery_results.json') for x in summary.get('recovery',[])]
    fault_matrix += [dict(scenario=name,status='PASS' if verified(test) else 'NOT TESTED',evidence=test) for name,test in [('A/B loss/duplication/reordering','test_seeded_fault_arbitration'),('Stale feeds','test_bounded_reorder_stale_reset_and_end'),('Lost ACK and fill on reconnect','test_lost_ack_fill_replayed_from_durable_venue_without_resend'),('Disk quota full','test_actual_sqlite_capacity_error_rolls_back_and_halts'),('Journal corruption','test_journal_corruption_and_resource_fail_closed'),('Full reorder window','test_full_reorder_window_accepts_the_gap_repair'),('Kill while lock blocked','test_kill_barrier_precedes_journal_lock_wait'),('Replica corruption','test_replication_corruption_and_directory_replacement_halt')]]
    fault_matrix += [dict(scenario=name,status='NOT TESTED',evidence=None) for name in ('Host CPU contention campaign','Host memory pressure campaign','Multi-host network partition','Disk power removal','All mixed production workloads at 110/150/200%','Broker submission after true remote disconnect')]
    write(output/'fault_injection_results.json',fault_matrix)
    write(output/'sanitizer_results.json',dict(commands=[x for x in summary.get('commands',[]) if any(n in x['name'] for n in ('sanitizer','tsan'))],leak_detection='detect_leaks=1 explicitly requested in final runner',static_analysis=context.get('static_analysis','NOT TESTED'),scope='ASan/UBSan/LeakSan native suite/bridge; inspect commands for SPSC and candidate journal/snapshot TSan coverage.'))
    fuzz_directory=Path(context.get('extended_fuzz_validation',context.get('validation',output)))
    campaign_directory=fuzz_directory/'native_fuzz_campaigns'
    nested=load(campaign_directory/'stage_results.json',{})
    fuzz_log=campaign_directory/'fuzz_itch_decoder.log' if nested else fuzz_directory/'native_fuzzer.log'
    text=fuzz_log.read_text() if fuzz_log.is_file() else ''
    fuzz_summary=load(fuzz_directory/'validation_summary.json',summary)
    match=re.search(r'Done (\d+) runs in (\d+) second',text)
    coverage=re.findall(r'cov: (\d+)',text)
    fuzz_ok=any(x['name']=='native_fuzzer' and x['exit_code']==0 for x in fuzz_summary.get('commands',[]))
    write(output/'fuzzing_results.json',dict(python=fuzz_summary.get('fuzzing',{}),native=dict(status='PASS' if fuzz_ok else 'NOT TESTED',executions=int(match[1]) if match else None,seconds=int(match[2]) if match else None,coverage_edges=int(coverage[-1]) if coverage else None,log=str(fuzz_log)),candidate_campaigns=nested,final_smoke=summary.get('fuzzing',{}),uncovered='No coverage-guided Python/SQLite journal fuzz campaign; mutation smoke only for Python protocols/config/snapshot.'))
    write(output/'soak_test_results.json',dict(control=control_soak,integrated=integrated_soak,longer_runs={name:'NOT TESTED' for name in ('1_hour','6_hours','24_hours','72_hours')},previous_failures=context.get('failed_soaks',[])))
    write(output/'correctness_report.json',dict(status='PASS' if tests.get('status')=='PASS' and reference else 'PARTIAL',tests=tests,historical=history,dataset_sha256='5d81c2e14a0f748b29c674b6a342796932702034b4dd341e39e9a9ec5bac610f',full_production_all_market='NOT TESTED'))
    latency=[dict(scope='durable_control',**x) for x in summary.get('control_benchmark',[])]
    integrated=summary.get('integrated',{})
    for name in ('tick_to_committed_ack','tick_to_committed_fill','hedge_submit_to_fill','queue_inclusive_tick_completion'):
        if integrated.get(name):latency.append(dict(scope='durable_native_owner' if backend=='native' else 'durable_local_pipes',component=name,**integrated[name]))
    if context.get('historical'):
        for folder in ('aapl_instrumented','market_instrumented'):
            path=Path(context['historical'])/folder/'latency.csv'
            if path.is_file():
                with path.open() as stream:latency.extend(dict(scope=folder,**x) for x in csv.DictReader(stream))
    throughput=[dict(scope='native_full_historical',trial=x['name'],**{k:v for k,v in x['counts'].items() if not isinstance(v,(dict,list))}) for x in history]
    throughput += [dict(scope='native_cached_load',trial=x['name'],**x['counts']) for x in summary.get('load_trials',[])]
    for x in summary.get('load_trials',[]):
        path=Path(context.get('validation',output))/x['name']/'latency.csv'
        if path.is_file():
            with path.open() as stream:latency.extend(dict(scope='native_cached_load',offered_rate=x['counts']['offered_rate'],trial=x['name'],**row) for row in csv.DictReader(stream))
    csv_write(output/'latency.csv',latency);csv_write(output/'throughput.csv',throughput)
    exchange=[]
    component=Path(context['components'])/'exchange_execution_latency.csv' if context.get('components') else None
    if component and component.is_file():
        with component.open() as stream:exchange=[dict(scope='isolated_native_64_slots',**x) for x in csv.DictReader(stream)]
    exchange += [x for x in latency if x['scope']=='durable_local_pipes']
    csv_write(output/'exchange_execution_latency.csv',exchange)
    write(output/'observability_results.json',observability or dict(status='NOT TESTED'))
    return readiness
