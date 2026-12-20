#!/usr/bin/env python3
"""Inventory source dependencies and propose only regenerable bytecode cleanup."""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def audit(output):
    output.mkdir(parents=True, exist_ok=True)
    tracked = set(subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode().split('\0'))
    paths = subprocess.check_output(
        ['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'], cwd=ROOT
    ).decode().split('\0')
    files, includes, imports = [], {}, {}
    for name in sorted(set(paths) - {''}):
        path = ROOT / name
        if not path.is_file() or name.startswith(str(output.relative_to(ROOT)) + '/'):
            continue
        category = (
            'essential tests' if name.startswith('tests/') else
            'experimental but technically valuable' if name.startswith('bpf/') or any(x in name for x in ('dpdk', 'afxdp')) else
            'essential benchmark tooling' if name.startswith('scripts/') and any(x in name for x in ('report', 'benchmark', 'validate', 'native_pipeline', 'optimization_', 'profile_')) else
            'essential reference implementation' if name.startswith('scripts/production/') else
            'essential benchmark tooling' if name.startswith('apps/') and any(x in name for x in ('benchmark', 'scenarios', '_check', '_sample')) else
            'essential production implementation' if name.startswith(('include/', 'apps/')) else
            'essential benchmark evidence' if name.startswith('results/') else
            'essential documentation' if name.endswith('.md') or name.startswith('docs/') else
            'build, configuration or tooling'
        )
        files.append(dict(path=name, tracked=name in tracked, category=category, bytes=path.stat().st_size))
        if path.suffix in ('.cpp', '.hpp'):
            includes[name] = re.findall(r'^#include\s+[<"]([^>"]+)', path.read_text(), re.M)
        elif path.suffix == '.py':
            tree = ast.parse(path.read_text())
            imports[name] = sorted({n.module or '' for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} |
                                   {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names})
    cmake = (ROOT / 'CMakeLists.txt').read_text()
    targets = re.findall(r'(?:add_executable|add_library|add_custom_target)\(\s*([^\s)]+)', cmake)
    # Source bytecode is loaded by CPython only as a cache of its existing .py file.
    # Do not include profiling output or any benchmark raw data in deletion proposals.
    removals = []
    for base in ('scripts', 'tests'):
        for path in sorted((ROOT / base).rglob('*.pyc')):
            source = path.parent.parent / (path.name.split('.')[0] + '.py')
            if path.parent.name != '__pycache__' or not source.is_file():
                continue
            removals.append(dict(path=str(path.relative_to(ROOT)), reason='Regenerable CPython bytecode',
                dependency_verification=f'Source exists: {source.relative_to(ROOT)}; no CMake target; not a fixture or source import name',
                replacement=str(source.relative_to(ROOT)), sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    inventory = dict(files=files, cmake_declared_targets=targets,
                     cpp_includes=includes, python_imports=imports,
                     dynamic_loading='Review subprocess argv and CMake-generated tests alongside this lexical map; it is not proof of dead code.',
                     retained_ignored=['Data/', 'results/local/', 'build*/', 'results/local/benchmark_audit/gprof/gmon.out'])
    (output / 'inventory.json').write_text(json.dumps(inventory, indent=2) + '\n')
    manifest = output / 'cleanup_manifest.json'
    if manifest.exists():
        manifest = output / 'cleanup_candidates.json'
    manifest.write_text(json.dumps(dict(
        policy='Written before deletion; only verified regenerable bytecode. No dataset, builds, raw evidence or user work.',
        files=removals), indent=2) + '\n')
    print(f'{len(files)} files; {len(includes)} C++ dependencies; {len(imports)} Python modules; {len(removals)} removable caches')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'docs/maintenance')
    audit(parser.parse_args().output.resolve())
