"""Check the real extractor executable against small length-prefixed ITCH files."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BINARY = str(Path(sys.argv.pop(1)).resolve())


def message(kind, length, locate=13):
    value = bytearray(length)
    value[0] = ord(kind)
    value[1:3] = locate.to_bytes(2, 'big')
    value[5:11] = (1).to_bytes(6, 'big')
    return value


def directory(symbol='AAPL', locate=13):
    value = message('R', 39, locate)
    value[11:19] = symbol.encode().ljust(8, b' ')
    return value


def add(symbol='AAPL', locate=13):
    value = message('A', 36, locate)
    value[11:19] = (1).to_bytes(8, 'big')
    value[19] = ord('B')
    value[20:24] = (100).to_bytes(4, 'big')
    value[24:32] = symbol.encode().ljust(8, b' ')
    value[32:36] = (1000000).to_bytes(4, 'big')
    return value


class ItchSampleExportTest(unittest.TestCase):
    def run_sample(self, messages, count=2, truncate=False):
        data = b''.join(len(value).to_bytes(2, 'big') + value for value in messages)
        if truncate:
            data = data[:-1]
        with tempfile.TemporaryDirectory() as directory_name:
            source = Path(directory_name) / 'sample.bin'
            source.write_bytes(data)
            return subprocess.run([BINARY, '--file', str(source), '--symbol', 'AAPL', '--count', str(count)],
                                  capture_output=True, text=True, timeout=5)

    def test_exact_records_selected_and_original_bytes_preserved(self):
        selected = [directory(), add()]
        result = self.run_sample([directory('MSFT', 14), add('MSFT', 14), *selected])
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual(output['records_scanned'], 4)
        self.assertEqual(output['book_events'], 1)
        self.assertEqual(output['stock_locate'], 13)
        self.assertEqual([bytes.fromhex(value) for value in output['messages']], selected)

    def test_truncated_input_refused(self):
        result = self.run_sample([directory(), add()], truncate=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Truncated', result.stderr)

    def test_incomplete_prefix_refused(self):
        result = self.run_sample([directory()])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Not enough', result.stderr)

    def test_duplicate_order_refused(self):
        result = self.run_sample([directory(), add(), add()], count=3)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Duplicate', result.stderr)

    def test_inconsistent_symbol_refused(self):
        result = self.run_sample([directory(), add('MSFT')])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('does not match', result.stderr)

    def test_count_cap_refused(self):
        result = self.run_sample([], count=1001)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('between 2 and 1000', result.stderr)


if __name__ == '__main__':
    unittest.main()
