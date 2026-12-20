"""Independently executable validation stages behind production_validate.sh."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

PROFILES=('native-performance','durable-performance','native-execution','protocol','recovery','fault-injection','fuzz')

def native_sanitizers(root,args,command):
    if args.sanitizers not in ('asan','all'):return
    sanitize=root/'build-production-sanitize'
    command('asan_configure',['cmake','-S',root,'-B',sanitize,'-DCMAKE_BUILD_TYPE=Debug',
        '-DPULSEBOOK_ENABLE_DPDK=OFF','-DPULSEBOOK_ENABLE_AF_XDP=OFF',
        '-DCMAKE_CXX_FLAGS=-fsanitize=address,undefined -fno-omit-frame-pointer'])
    command('asan_build',['cmake','--build',sanitize,'--parallel','2'])
    env=dict(os.environ,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1',UBSAN_OPTIONS='halt_on_error=1')
    command('asan_tests',['ctest','--test-dir',sanitize,'--output-on-failure','-E','production_controls'],600,env)
    if args.sanitizers=='all':
        tsan=root/'build-production-tsan'
        command('tsan_configure',['cmake','-S',root,'-B',tsan,'-DCMAKE_BUILD_TYPE=Debug',
            '-DPULSEBOOK_ENABLE_DPDK=OFF','-DPULSEBOOK_ENABLE_AF_XDP=OFF',
            '-DCMAKE_CXX_FLAGS=-fsanitize=thread -fno-omit-frame-pointer'])
        command('tsan_build',['cmake','--build',tsan,'--target','pulsebook_test_native_execution',
            'pulsebook_test_native_feed','pulsebook_test_native_standby','pulsebook_test_binary_journal',
            'pulsebook_test_journal_snapshot','pulsebook_test_spsc_queue','--parallel','2'])
        command('tsan_tests',['ctest','--test-dir',tsan,'--output-on-failure','-R',
            'native_execution|native_feed|native_standby|binary_journal|journal_snapshot|spsc_queue'],300,
            dict(os.environ,TSAN_OPTIONS='halt_on_error=1'))

def run(args):
    root=Path(__file__).resolve().parents[2]
    output=(args.output_dir or root/'results/local'/datetime.now(ZoneInfo('Asia/Kolkata')).strftime('stage_%Y%m%d_%H%M%S')).resolve()
    if args.cpu not in os.sched_getaffinity(0):raise ValueError('CPU is not allowed')
    if args.benchmark_samples is not None and not 1<=args.benchmark_samples<=100000:raise ValueError('sample bound')
    if not 1<=args.integrated_samples<=7500:raise ValueError('integrated sample bound')
    if args.fuzz_seconds is not None and not 1<=args.fuzz_seconds<=3600:raise ValueError('fuzz duration bound: 1..3600 seconds per native target')
    if not 0<=args.native_load_seconds<=300:raise ValueError('native load duration bound: 0..300 seconds per rate')
    longest=max(args.native_soak_seconds,900 if args.native_soak_15m else 0)
    if not 0<=args.native_soak_seconds<=86400 or not 0<args.native_soak_rate<=10000 or longest*args.native_soak_rate+1>500000:
        raise ValueError('native soak must fit 500000 ticks and 86400 seconds')
    output.mkdir(parents=True,exist_ok=False)
    build=args.build_dir.resolve();summary=dict(profile=args.profile,status='RUNNING',commands=[],results={},scope='Local simulation; native execution profile uses C++ per-order pipeline, Python profiles retained as reference')
    def save():(output/'stage_results.json').write_text(json.dumps(summary,indent=2)+'\n')
    def command(name,argv,timeout=3600,env=None):
        print(name,flush=True);began=time.monotonic()
        with (output/(name+'.log')).open('w') as log:
            result=subprocess.run(list(map(str,argv)),cwd=root,stdout=log,stderr=subprocess.STDOUT,timeout=timeout,env=env)
        summary['commands'].append(dict(name=name,argv=list(map(str,argv)),exit_code=result.returncode,elapsed_seconds=time.monotonic()-began));save()
        if result.returncode:raise RuntimeError(name+' failed; inspect its log')
    (output/'source_manifest.json').write_text(json.dumps({str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for base in ('apps','include','scripts','tests') for p in (root/base).rglob('*') if p.is_file() and p.suffix in ('.py','.hpp','.cpp','.sh')},indent=2)+'\n')
    (output/'environment.txt').write_text(subprocess.run(['uname','-a'],capture_output=True,text=True).stdout+subprocess.run(['lscpu'],capture_output=True,text=True).stdout+'\nCPU affinity requested: '+str(args.cpu)+'\n')
    try:
        if not args.skip_build:
            command('configure',['cmake','-S',root,'-B',build,'-DCMAKE_BUILD_TYPE=Release','-DPULSEBOOK_ENABLE_DPDK=OFF','-DPULSEBOOK_ENABLE_AF_XDP=OFF','-DPULSEBOOK_HARDENING=ON'])
            command('build',['cmake','--build',build,'--parallel','2'])
        if args.profile=='native-performance':
            command('components',['taskset','-c',args.cpu,build/'pulsebook_component_benchmark','--output',output/'components','--iterations',args.benchmark_samples or 100000])
            command('accounting_reference',[sys.executable,'-B',root/'tests/test_accounting_reference.py',build/'pulsebook_accounting_check'])
        elif args.profile=='native-execution':
            from .native_pipeline import run as native_run,load_sweep
            peer=args.producer_cpu
            if peer is None:peer=next(c for c in sorted(os.sched_getaffinity(0)) if c!=args.cpu)
            command('all_tests',['ctest','--test-dir',build,'--output-on-failure'],600)
            native_sanitizers(root,args,command)
            for mode,batch in (('memory',1),('strict',1),('group',64),('async',64)):
                summary['results'][mode]=native_run(output/mode,build/'pulsebook_production_native',args.integrated_samples,
                    mode=mode,batch=batch,cpu=args.cpu,producer_cpu=peer,snapshot=mode!='memory');save()
            if args.native_load_seconds:
                summary['results']['load']=load_sweep(output/'load',build/'pulsebook_production_native',args.cpu,peer,args.native_load_seconds);save()
            durations=([900] if args.native_soak_15m else [])
            if args.native_soak_seconds and args.native_soak_seconds not in durations:durations.append(args.native_soak_seconds)
            for duration in durations:
                count=int(duration*args.native_soak_rate)+1
                key='soak_'+str(duration)+'s'
                summary['results'][key]=native_run(output/key,build/'pulsebook_production_native',count,
                    args.native_soak_rate,'strict',1,args.cpu,peer,True);save()
            if args.dataset and args.historical=='full':
                command('full_reference',['taskset','-c',args.cpu,build/'pulsebook_historical_benchmark',
                    '--dataset',args.dataset,'--output',output/'full_reference','--full-market','--verify','--no-instrumentation'],3600)
        elif args.profile=='durable-performance' and not args.python_reference:
            from .native_pipeline import run as native_run
            peer=args.producer_cpu
            if peer is None:peer=next(c for c in sorted(os.sched_getaffinity(0)) if c!=args.cpu)
            for mode,batch in (('memory',1),('strict',1),('group',64),('async',64)):
                summary['results'][mode]=native_run(output/mode,build/'pulsebook_production_native',args.integrated_samples,
                    mode=mode,batch=batch,cpu=args.cpu,producer_cpu=peer,snapshot=mode!='memory');save()
        elif args.profile=='durable-performance':
            from .profile_pipeline import run as profile
            from .integrated import run as integrated
            original=os.sched_getaffinity(0)
            os.sched_setaffinity(0,{args.cpu})
            try:
                summary['results']['profile']=profile(output/'profile',build/'pulsebook_production_native',args.integrated_samples,0)
                summary['results']['integrated']=integrated(output/'integrated',build/'pulsebook_production_native',args.integrated_samples,0)
                command('journal',[build/'pulsebook_journal_benchmark','--output',output/'journal','--count',args.benchmark_samples or 1000])
                command('snapshot',[build/'pulsebook_snapshot_benchmark','--output',output/'snapshot','--count',args.benchmark_samples or 1000])
            finally:os.sched_setaffinity(0,original)
        elif args.profile=='protocol':
            env=dict(os.environ,PULSE_PRODUCTION_NATIVE=str(build/'pulsebook_production_native'))
            command('protocol',[sys.executable,'-B',root/'tests/test_production.py','ProtocolTests','FeedTests','NativeIntegration','TransportBoundaryTests','MarketBatchTests','--evidence-json',output/'test_results.json'],env=env)
        elif args.profile in ('recovery','fault-injection'):
            from .validation import faults
            from .validation_extra import measure
            summary['results']['faults']=faults(output/'faults')
            summary['results']['takeover']=measure(output/'takeover')
            command('journal_crash_tests',[build/'pulsebook_test_binary_journal'])
        elif args.profile=='fuzz':
            seconds=args.fuzz_seconds or 300
            for target in ('itch_decoder','journal_accounting'):
                binary=output/('fuzz_'+target)
                command('build_'+target,['clang++','-std=c++20','-O1','-g','-fsanitize=fuzzer,address,undefined','-I',root/'include',root/'tests'/('fuzz_'+target+'.cpp'),'-o',binary])
                corpus=output/(target+'_corpus');corpus.mkdir()
                if target=='journal_accounting':
                    import struct,zlib
                    record=bytearray(96);record[:8]=b'PULSWAL1';struct.pack_into('!IIQII',record,8,1,96,1,1,0);struct.pack_into('!I',record,88,zlib.crc32(record[:88]));(corpus/'journal').write_bytes(record)
                    (corpus/'fill').write_bytes(b'\x01'+struct.pack('!IQ',10,100))
                    header=bytearray(32);header[:8]=b'PULJSNP1';struct.pack_into('!I',header,8,1);struct.pack_into('!QQ',header,16,1,96);struct.pack_into('!I',header,12,zlib.crc32(header));(corpus/'snapshot').write_bytes(header+record)
                else:
                    from .integrated import itch
                    (corpus/'directory').write_bytes(itch('R',b'AAPL    '+bytes(20)))
                    (corpus/'session').write_bytes(itch('S',b'Q',0))
                    # Reach actual restoration, not only checkpoint rejects.
                    from .local_exchange import Native
                    import struct
                    native=Native(build/'pulsebook_production_native',output/'seed_state')
                    try:
                        native.request('B '+itch('R',b'AAPL    '+bytes(20)).hex())
                        native.request('B '+itch('A',struct.pack('!QcI8sI',1,b'B',10,b'AAPL    ',100)).hex())
                        native.request('S 3 '+b'LOCAL00001'.hex())
                        (corpus/'checkpoint').write_bytes((output/'seed_state/book.snapshot').read_bytes())
                    finally:native.close()
                env=dict(os.environ,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1',UBSAN_OPTIONS='halt_on_error=1')
                command('fuzz_'+target,['taskset','-c',args.cpu,binary,'-max_total_time='+str(seconds),'-timeout=2','-rss_limit_mb=1024','-artifact_prefix='+str(output)+'/',corpus],seconds+120,env)
        summary['status']='PASS'
    except (Exception,KeyboardInterrupt) as error:
        summary.update(status='FAIL',error=type(error).__name__+': '+str(error))
    finally:save();print('Results:',output,'Status:',summary['status'],flush=True)
    return 0 if summary['status']=='PASS' else 1
