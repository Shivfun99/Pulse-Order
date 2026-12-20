"""Check ownership and cleanup without creating network interfaces."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import afxdp_veth_probe as veth


class VethGuardTest(unittest.TestCase):
    def test_existing_name_is_never_replaced(self):
        pair = veth.TemporaryVeth('test')
        with patch.object(veth.probe, 'command', return_value=json.dumps([dict(ifname=pair.peer)])) as run:
            with self.assertRaisesRegex(RuntimeError, 'already exists'):
                pair.__enter__()
            self.assertEqual(run.call_count, 1)
            self.assertFalse(pair.created)

    def test_partial_setup_failure_deletes_owned_pair(self):
        pair = veth.TemporaryVeth('test')
        def command(*args):
            if args[:4] == ('ip', '-j', 'link', 'show'):
                return json.dumps([dict(ifname=pair.nic, ifindex=31)]) if pair.created else '[]'
            if args == ('ip', 'link', 'set', pair.nic, 'up'):
                raise RuntimeError('setup failed')
            return ''
        with patch.object(veth.probe, 'command', side_effect=command) as run, patch.object(veth.probe, 'link_info', return_value=dict(ifindex=31)):
            with self.assertRaisesRegex(RuntimeError, 'setup failed'):
                pair.__enter__()
            run.assert_any_call('ip', 'link', 'delete', pair.nic)
            self.assertTrue(pair.cleaned)
            self.assertFalse(pair.created)

    def test_replaced_interface_is_never_deleted(self):
        pair = veth.TemporaryVeth('test')
        pair.created, pair.ifindex = True, 31
        with patch.object(veth.probe, 'command', return_value=json.dumps([dict(ifname=pair.nic, ifindex=32)])) as run:
            with self.assertRaisesRegex(RuntimeError, 'different index'):
                pair.cleanup()
            self.assertEqual(run.call_count, 1)
            self.assertFalse(pair.cleaned)

    def test_already_removed_pair_and_repeated_cleanup(self):
        pair = veth.TemporaryVeth('test')
        pair.created, pair.ifindex = True, 31
        with patch.object(veth.probe, 'command', return_value='[]') as run:
            pair.cleanup()
            pair.cleanup()
            self.assertTrue(pair.cleaned)
            self.assertEqual(run.call_count, 1)

    def test_unrecorded_identity_is_not_deleted(self):
        pair = veth.TemporaryVeth('test')
        pair.created = True
        with patch.object(veth.probe, 'command', return_value=json.dumps([dict(ifname=pair.nic, ifindex=31)])) as run:
            with self.assertRaisesRegex(RuntimeError, 'unverified deletion'):
                pair.cleanup()
            self.assertEqual(run.call_count, 1)
            self.assertFalse(pair.cleaned)


if __name__ == '__main__':
    unittest.main()
