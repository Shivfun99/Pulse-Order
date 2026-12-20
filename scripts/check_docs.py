#!/usr/bin/env python3
"""Check repository Markdown links and fixtures; optionally parse Mermaid with Node."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]


def check(module=None):
    documents = sorted((ROOT / 'docs').rglob('*.md')) + [ROOT / name for name in
                 ('README.md', 'CONTRIBUTING.md', 'SECURITY.md')]
    errors, blocks = [], []
    links = 0
    for path in documents:
        content = path.read_text()
        for match in re.finditer(r'```mermaid\s*\n(.*?)```', content, re.S):
            blocks.append(dict(file=str(path.relative_to(ROOT)), code=match.group(1)))
        # Literal example links inside fenced code are not navigation links.
        prose = re.sub(r'```.*?```', '', content, flags=re.S)
        for destination in re.findall(r'!?\[[^\]]*\]\(([^)]+)\)', prose):
            destination = destination.strip().split(' "', 1)[0].strip('<>')
            if not destination or destination.startswith(('#', 'http:', 'https:', 'mailto:')):
                continue
            links += 1
            target = unquote(destination.split('#', 1)[0])
            if not (path.parent / target).exists():
                errors.append(f'{path.relative_to(ROOT)}: missing {target}')
    expected = json.loads((ROOT / 'tests/fixtures/itch_demo_expected.json').read_text())
    raw = bytes.fromhex((ROOT / 'tests/fixtures/itch_demo.hex').read_text())
    records, offset = [], 0
    while offset < len(raw):
        size = int.from_bytes(raw[offset:offset+2], 'big')
        record = raw[offset+2:offset+2+size]
        if not size or len(record) != size:
            raise ValueError('invalid demo framing')
        records.append(record)
        offset += 2 + size
    assert len(records) == expected['records'] and records[-1].hex() == expected['add_message_hex']
    add = records[-1]
    fields = dict(locate=int.from_bytes(add[1:3], 'big'), timestamp_ns=int.from_bytes(add[5:11], 'big'),
                  reference=int.from_bytes(add[11:19], 'big'), side=chr(add[19]),
                  quantity=int.from_bytes(add[20:24], 'big'), symbol=add[24:32].decode().strip(),
                  price_ticks=int.from_bytes(add[32:36], 'big'))
    assert all(expected[k] == value for k, value in fields.items())
    protocol = (ROOT / 'docs/protocols/ITCH.md').read_text()
    hex_example = re.search(r'```text\n([0-9a-f\s]+)```', protocol).group(1)
    assert bytes.fromhex(hex_example) == add, 'documented bytes differ from fixture'
    if errors:
        raise ValueError('\n'.join(errors))
    if module:
        with tempfile.TemporaryDirectory(prefix='pulse-docs-') as folder:
            source = Path(folder) / 'blocks.json'
            source.write_text(json.dumps(blocks))
            js = """import fs from 'node:fs';
const {JSDOM} = await import(process.argv[3]);
const dom = new JSDOM('<!doctype html><html><body></body></html>');
globalThis.window = dom.window;
globalThis.document = dom.window.document;
const mermaid = (await import(process.argv[1])).default;
mermaid.initialize({startOnLoad:false, securityLevel:'strict'});
for (const block of JSON.parse(fs.readFileSync(process.argv[2], 'utf8'))) {
  try { await mermaid.parse(block.code); }
  catch (error) { console.error(block.file + ': ' + error.message); process.exitCode = 1; }
}
"""
            jsdom = module.resolve().parents[2] / 'jsdom/lib/api.js'
            subprocess.run(['node', '--input-type=module', '-e', js, str(module.resolve()), str(source), str(jsdom)], check=True)
    print(f'{len(documents)} documents; {links} local links; fixture fields/hex PASS; '
          f'{len(blocks)} Mermaid blocks ' + ('parsed' if module else '(syntax parser not requested)'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mermaid-module', type=Path,
        help='Path to mermaid/dist/mermaid.core.mjs (Mermaid 11.12.0 and jsdom 26.1.0 in the same temporary npm prefix)')
    check(parser.parse_args().mermaid_module)
