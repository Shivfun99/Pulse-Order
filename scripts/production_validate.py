#!/usr/bin/env python3
"""Local simulation validation. Never configures live trading or changes networking."""
import argparse
import csv
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time
from zoneinfo import ZoneInfo
from production.runtime import SafetyError
from production.validation import benchmark,faults,fuzz,soak
from production.stages import PROFILES

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset',type=Path)
    parser.add_argument('--symbol',default='AAPL')
    parser.add_argument('--profile',choices=('quick','standard','full',*PROFILES),default='quick')
    parser.add_argument('--cpu',type=int,default=min(os.sched_getaffinity(0)))
    parser.add_argument('--producer-cpu',type=int)
    parser.add_argument('--repetitions',type=int,default=1)
    parser.add_argument('--rates',default='100000,250000,500000,750000,900000,1000000,1100000,1500000,2000000')
    parser.add_argument('--fault-injection',choices=('none','standard'),default='standard')
    parser.add_argument('--recovery-tests',action=argparse.BooleanOptionalAction,default=True)
    parser.add_argument('--sanitizers',choices=('none','asan','all'))
    parser.add_argument('--fuzz-seconds',type=int)
    parser.add_argument('--soak-seconds',type=int)
    parser.add_argument('--soak-rate',type=int,default=32)
    parser.add_argument('--benchmark-samples',type=int)
    parser.add_argument('--integrated-samples',type=int,default=1000)
    parser.add_argument('--integrated-soak-seconds',type=int,default=0)
    parser.add_argument('--integrated-soak-rate',type=int,default=4)
    parser.add_argument('--historical',choices=('none','prefix','full'))
    parser.add_argument('--build-dir',type=Path,default=ROOT/'build-production')
    parser.add_argument('--output-dir',type=Path)
    parser.add_argument('--skip-build',action='store_true')
    parser.add_argument('--python-reference',action='store_true',help='profile the preserved Python/SQLite baseline')
    parser.add_argument('--native-load-seconds',type=int,default=0)
    parser.add_argument('--native-soak-seconds',type=int,default=0)
    parser.add_argument('--native-soak-15m',action='store_true',help='run a separate 15-minute native soak before the requested duration')
    parser.add_argument('--native-soak-rate',type=float,default=4)
    parser.add_argument('--safeguards',choices=('required',),default='required')
    args=parser.parse_args()
    if args.profile in PROFILES:
        from production.stages import run
        return run(args)
    if args.producer_cpu is None:args.producer_cpu=next((c for c in sorted(os.sched_getaffinity(0)) if c!=args.cpu),args.cpu)
    if args.cpu not in os.sched_getaffinity(0) or args.producer_cpu not in os.sched_getaffinity(0) or args.cpu==args.producer_cpu:parser.error('choose two allowed distinct CPUs')
    if args.repetitions<1 or args.repetitions>20 or not 1<=args.soak_rate<=10000:parser.error('invalid repetition/rate bounds')
    defaults={'quick':(1,0,1000,'none','none'),'standard':(10,900,10000,'prefix','asan'),'full':(300,900,100000,'full','all')}
    fuzz_seconds,soak_seconds,samples,historical,sanitizers=defaults[args.profile]
    args.fuzz_seconds=fuzz_seconds if args.fuzz_seconds is None else args.fuzz_seconds
    args.soak_seconds=soak_seconds if args.soak_seconds is None else args.soak_seconds
    args.benchmark_samples=samples if args.benchmark_samples is None else args.benchmark_samples
    args.historical=historical if args.historical is None else args.historical
    args.sanitizers=sanitizers if args.sanitizers is None else args.sanitizers
    if not 0<=args.fuzz_seconds<=3600 or not 0<=args.soak_seconds<=259200 or not 1<=args.benchmark_samples<=100000:
        parser.error('invalid fuzz/soak/sample bound')
    tick_ceiling=7500 if args.python_reference else 500000
    if not 1<=args.integrated_samples<=tick_ceiling or not 0<=args.integrated_soak_seconds<=86400 or not 1<=args.integrated_soak_rate<=100 or args.integrated_soak_seconds*args.integrated_soak_rate+1>tick_ceiling:
        parser.error('integrated run exceeds its backend resource/duration bounds')
    try:
        rates=list(map(int,args.rates.split(',')))
        if not rates or not all(1<=r<=1000000000 for r in rates):raise ValueError
    except ValueError:parser.error('invalid rates')
    if args.historical!='none' and (not args.dataset or not args.dataset.is_file()):parser.error('historical validation requires an existing dataset')
    os.sched_setaffinity(0,{args.cpu,args.producer_cpu})
    output=(args.output_dir or ROOT/'results/local'/datetime.now(ZoneInfo('Asia/Kolkata')).strftime('production_validation_%Y%m%d_%H%M%S')).resolve()
    output.mkdir(parents=True,exist_ok=False);build=args.build_dir.resolve()
    config={k:str(v) if isinstance(v,Path) else v for k,v in vars(args).items()}
    summary=dict(status='RUNNING',config=config,commands=[],failures=[],reproduction_command=shlex.join(['./scripts/production_validate.sh',*sys.argv[1:]]))
    def save():(output/'validation_summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    def command(name,argv,timeout=3600):
        print(name,flush=True);started=time.monotonic()
        with (output/(name+'.log')).open('w') as stream:
            try:result=subprocess.run(list(map(str,argv)),cwd=ROOT,stdout=stream,stderr=subprocess.STDOUT,timeout=timeout);code=result.returncode
            except subprocess.TimeoutExpired:code=124
        summary['commands'].append(dict(name=name,command=list(map(str,argv)),exit_code=code,wall_seconds=time.monotonic()-started))
        if code:summary['failures'].append(dict(name=name,exit_code=code))
        save();return code
    source={}
    for base in ('include','apps','scripts','tests'):
        for p in (ROOT/base).rglob('*'):
            if p.is_file() and p.suffix in ('.cpp','.hpp','.py','.sh'):source[str(p.relative_to(ROOT))]=hashlib.sha256(p.read_bytes()).hexdigest()
    (output/'source_manifest.json').write_text(json.dumps(source,indent=2)+'\n')
    (output/'environment.txt').write_text(subprocess.run(['uname','-a'],capture_output=True,text=True).stdout+subprocess.run(['lscpu'],capture_output=True,text=True).stdout+'\nPython: '+sys.version+'\nAffinity: '+str(sorted(os.sched_getaffinity(0)))+'\nNo system/driver/security settings changed.\n')
    try:
        if not args.skip_build:
            if command('configure',['cmake','-S',ROOT,'-B',build,'-DCMAKE_BUILD_TYPE=Release','-DPULSEBOOK_ENABLE_DPDK=OFF','-DPULSEBOOK_ENABLE_AF_XDP=OFF','-DPULSEBOOK_HARDENING=ON']):raise SafetyError('configure failed')
            if command('build',['cmake','--build',build,'--parallel','2']):raise SafetyError('build failed')
        command('core_tests',['ctest','--test-dir',build,'--output-on-failure','-E','production_controls'],300)
        command('production_tests',['cmake','-E','env','PULSE_PRODUCTION_NATIVE='+str(build/'pulsebook_production_native'),sys.executable,'-B',ROOT/'tests/test_production.py','--evidence-json',output/'test_results.json'],300)
        if summary['failures']:raise SafetyError('test failure; do not continue benchmarks')
        print('durable_control_benchmark',flush=True)
        summary['control_benchmark']=benchmark(output/'control_benchmark',args.benchmark_samples)
        if args.python_reference:
            from production.integrated import run as integrated_run
        else:
            from production.native_pipeline import integrated_report
            def integrated_run(folder,binary,count,rate=0):
                return integrated_report(folder,binary,count,rate,args.cpu,args.producer_cpu)
        print('integrated_tick_to_fill',flush=True)
        summary['integrated']=integrated_run(output/'integrated',build/'pulsebook_production_native',args.integrated_samples)
        command('native_components',[build/'pulsebook_component_benchmark','--output',output/'components','--iterations','100000'],300)
        if args.profile=='full' and args.python_reference:
            candidate_samples=min(args.benchmark_samples,10000)
            command('native_journal_candidate',[build/'pulsebook_journal_benchmark','--output',output/'journal_candidate','--count',candidate_samples],600)
            command('native_snapshot_candidate',[build/'pulsebook_snapshot_benchmark','--output',output/'snapshot_candidate','--count',candidate_samples],60)
            from production.profile_pipeline import run as profile_pipeline
            summary['pipeline_profile']=profile_pipeline(output/'pipeline_profile',build/'pulsebook_production_native',args.integrated_samples,0)
        from production.validation_extra import measure as extra_measurements
        print('failover_and_observability',flush=True)
        extra_measurements(output/'additional_measurements')
        if args.recovery_tests or args.fault_injection=='standard':
            print('isolated_crash_faults',flush=True);summary['recovery']=faults(output/'recovery')
        print('parser_fuzz_smoke',flush=True);summary['fuzzing']=fuzz(output/'fuzz',args.fuzz_seconds)
        clang=shutil.which('clang++')
        if args.profile=='full' and args.fuzz_seconds:
            if command('native_fuzzer',[sys.executable,'-B',ROOT/'scripts/production_validate.py','--profile','fuzz','--skip-build','--fuzz-seconds',args.fuzz_seconds,'--cpu',args.cpu,'--build-dir',build,'--output-dir',output/'native_fuzz_campaigns'],2*args.fuzz_seconds+300):
                raise SafetyError('native fuzz campaign failed')
        if clang and args.fuzz_seconds and args.profile!='full':
            fuzzer=output/'fuzz_itch_decoder'
            if not command('fuzzer_build',[clang,'-std=c++20','-O1','-g','-fsanitize=fuzzer,address,undefined','-I',ROOT/'include',ROOT/'tests/fuzz_itch_decoder.cpp','-o',fuzzer],300):
                corpus=output/'itch_corpus';corpus.mkdir()
                for kind,size in {'S':12,'R':39,'H':25,'A':36,'F':40,'E':31,'C':36,'X':23,'D':19,'U':35,'P':44,'Q':40,'B':19}.items():
                    seed=bytearray(size);seed[0]=ord(kind);seed[1:3]=(13).to_bytes(2,'big');seed[5:11]=(1000).to_bytes(6,'big')
                    if kind=='S':seed[11]=ord('Q')
                    if kind in 'RH':seed[11:19]=b'AAPL    '
                    if kind=='H':seed[19]=ord('T')
                    if kind in 'AF':seed[11:19]=(1).to_bytes(8,'big');seed[19]=ord('B');seed[20:24]=(10).to_bytes(4,'big');seed[24:32]=b'AAPL    ';seed[32:36]=(100).to_bytes(4,'big')
                    (corpus/('seed_'+kind)).write_bytes(seed)

                if args.dataset:
                    with args.dataset.open('rb') as stream:
                        for i in range(1000):
                            length=stream.read(2)
                            if len(length)!=2:break
                            raw=stream.read(int.from_bytes(length,'big'))
                            if raw:(corpus/str(i)).write_bytes(raw)
                # A valid native checkpoint seed is needed to reach restoration
                # logic; random bytes alone mostly exercise magic/length rejects.
                from production.integrated import itch
                from production.local_exchange import Native
                import struct
                seed_native=Native(build/'pulsebook_production_native',output/'checkpoint_seed_state')
                try:
                    seed_native.request('B '+itch('R',b'AAPL    '+bytes(20)).hex())
                    for ident,side in ((1,b'B'),(2,b'S')):
                        seed_native.request('B '+itch('A',struct.pack('!QcI8sI',ident,side,10,b'AAPL    ',99 if side==b'B' else 101)).hex())
                    seed_native.request('S 4 '+b'LOCAL00001'.hex())
                    shutil.copyfile(output/'checkpoint_seed_state/book.snapshot',corpus/'seed_book_checkpoint')
                finally:seed_native.close()
                command('native_fuzzer',['cmake','-E','env','ASAN_OPTIONS=detect_leaks=1:halt_on_error=1','UBSAN_OPTIONS=halt_on_error=1',fuzzer,'-max_total_time='+str(args.fuzz_seconds),'-timeout=2','-rss_limit_mb=1024',corpus],args.fuzz_seconds+60)
        if args.sanitizers!='none':
            sanitize=ROOT/'build-production-sanitize'
            command('sanitizer_configure',['cmake','-S',ROOT,'-B',sanitize,'-DCMAKE_BUILD_TYPE=Debug','-DPULSEBOOK_ENABLE_DPDK=OFF','-DPULSEBOOK_ENABLE_AF_XDP=OFF','-DCMAKE_CXX_FLAGS=-fsanitize=address,undefined -fno-omit-frame-pointer'])
            if not command('sanitizer_build',['cmake','--build',sanitize,'--parallel','2']):
                command('sanitizer_tests',['cmake','-E','env','ASAN_OPTIONS=detect_leaks=1:halt_on_error=1','UBSAN_OPTIONS=halt_on_error=1','ctest','--test-dir',sanitize,'--output-on-failure','-E','production_controls'],300)
                command('sanitizer_native_integration',['cmake','-E','env','ASAN_OPTIONS=detect_leaks=1:halt_on_error=1','UBSAN_OPTIONS=halt_on_error=1','PULSE_PRODUCTION_NATIVE='+str(sanitize/'pulsebook_production_native'),sys.executable,'-B',ROOT/'tests/test_production.py','NativeIntegration','--evidence-json',output/'sanitizer_native_tests.json'],300)
        if args.sanitizers=='all':
            tsan=ROOT/'build-production-tsan'
            command('tsan_configure',['cmake','-S',ROOT,'-B',tsan,'-DCMAKE_BUILD_TYPE=Debug','-DPULSEBOOK_ENABLE_DPDK=OFF','-DPULSEBOOK_ENABLE_AF_XDP=OFF','-DCMAKE_CXX_FLAGS=-fsanitize=thread -fno-omit-frame-pointer'])
            targets=('pulsebook_test_spsc_queue','pulsebook_test_binary_journal','pulsebook_test_journal_snapshot')
            if not command('tsan_build',['cmake','--build',tsan,'--parallel','2','--target',*targets]):
                for target in targets:
                    name='tsan_spsc' if target=='pulsebook_test_spsc_queue' else 'tsan_'+target.removeprefix('pulsebook_test_')
                    command(name,[tsan/target],60)
        if args.historical!='none':
            from benchmark_all import dataset_manifest
            print('dataset_checksum',flush=True);summary['dataset']=dataset_manifest(args.dataset.resolve())
            full=args.historical=='full';count=[] if full else ['--max-records','20000000']
            trials=[('aapl_reference',['--symbol',args.symbol,'--verify','--no-instrumentation']),('market_reference',['--full-market','--verify','--no-instrumentation']),('market_instrumented',['--full-market'])]
            trials += [(f'market_throughput_{run}',['--full-market','--no-instrumentation']) for run in range(args.repetitions)]
            summary['historical']=[]
            for name,options in trials:
                folder=output/name
                command(name,['taskset','-c',args.cpu,build/'pulsebook_historical_benchmark','--dataset',args.dataset.resolve(),'--output',folder,*count,*options],7200)
                file=folder/'counts.json';data=json.loads(file.read_text()) if file.exists() else {}
                summary['historical'].append(dict(name=name,counts=data))
                if full and (not data.get('complete_to_eof') or data.get('error')):raise SafetyError('incomplete full historical run')
            if full:
                target=json.loads((ROOT/'results/2026-12-19/full_market_reference/counts.json').read_text())
                from benchmark_all import reference_counts_match
                if not all(reference_counts_match(row['counts'],target) for row in summary['historical'] if row['name'].startswith('market')):raise SafetyError('historical reference/count regression')
        if args.dataset and args.profile!='quick':
            summary['load_trials']=[]
            for run in range(args.repetitions):
                for rate in rates:
                    name=f'load_{rate}_{run}';folder=output/name
                    command(name,[build/'pulsebook_load_benchmark','--dataset',args.dataset.resolve(),'--full-market','--rate',rate,'--count','100000','--cpu',args.cpu,'--producer-cpu',args.producer_cpu,'--output',folder],600)
                    file=folder/'counts.json';counts=json.loads(file.read_text()) if file.exists() else {}
                    summary['load_trials'].append(dict(name=name,counts=counts))
                    if counts.get('processed')!=100000 or counts.get('drops') or counts.get('gap_events'):raise SafetyError('load delivery failure')
        print('durable_simulation_soak',flush=True);summary['soak']=soak(output/'soak',args.soak_seconds,args.soak_rate)
        if args.integrated_soak_seconds:
            print('integrated_durable_soak',flush=True)
            summary['integrated_soak']=integrated_run(output/'integrated_soak',build/'pulsebook_production_native',args.integrated_soak_seconds*args.integrated_soak_rate+1,args.integrated_soak_rate)
        summary['status']='PASS' if not summary['failures'] else 'FAIL'
    except (Exception,KeyboardInterrupt) as error:
        summary['status']='INCOMPLETE';summary['error']=str(error)
    finally:
        fields=['component','samples','retained','minimum_ns','mean_ns','p50_ns','p90_ns','p95_ns','p99_ns','p999_ns','p9999_ns','maximum_ns','stddev_ns','wall_seconds','cpu_seconds','cpu_utilization_percent','achieved_messages_per_second','peak_rss_kib','policy','boundary']
        with (output/'latency.csv').open('w',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore');writer.writeheader();writer.writerows(summary.get('control_benchmark',[]))
        save()
        from production.evidence import generate
        generate(output,summary,dict(validation=str(output),components=str(output/'components'),additional=str(output/'additional_measurements')))
        print('Results:',output,'\nStatus:',summary['status'],flush=True)
    return 0 if summary['status']=='PASS' else 1


if __name__=='__main__':raise SystemExit(main())
