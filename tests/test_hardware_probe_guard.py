"""Test failure cleanup without root, network access or a physical device."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

spec = importlib.util.spec_from_file_location(
    'hardware_probe', Path(__file__).resolve().parents[1] / 'scripts/hardware_bypass_probe.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class HardwareProbeGuardTest(unittest.TestCase):
    def test_firmware_direct_mapping_blocks_attachment(self):
        with tempfile.TemporaryDirectory() as directory:
            group = Path(directory)
            (group / 'reserved_regions').write_text(
                '0x1000 0x1fff direct\n0xfee00000 0xfeefffff msi\n')
            with self.assertRaisesRegex(RuntimeError, 'Linux blocks VFIO attachment'):
                probe.check_reserved_regions(group)
            (group / 'reserved_regions').write_text(
                '0x1000 0x1fff direct-relaxable\n0xfee00000 0xfeefffff msi\n')
            self.assertEqual(len(probe.check_reserved_regions(group)), 2)

    def test_same_interface_refused(self):
        with self.assertRaisesRegex(RuntimeError, 'different interfaces'):
            probe.inspect('wlp3s0', 'wlp3s0')

    def test_run_requires_root_before_creating_logs(self):
        with patch.object(probe.os, 'geteuid', return_value=1000):
            with self.assertRaisesRegex(RuntimeError, 'sudo'):
                probe.run({})

    def test_partial_bind_failure_restores_original_driver_and_connection(self):
        state = {'device': '/unused/device', 'pci': '0000:02:00.0', 'original_driver': 'r8169',
                 'wired': 'enp2s0', 'peer': 'wlp3s0', 'connection_uuid': 'original-connection'}
        calls = []

        def command(*args, **_kwargs):
            calls.append(args)
            if '--bind=vfio-pci' in args:
                raise RuntimeError('injected partial bind failure')
            if 'connection.uuid' in args:
                return 'original-connection'
            return ''

        with tempfile.TemporaryDirectory() as directory:
            with (patch.object(probe, 'ROOT', Path(directory)),
                  patch.object(probe.os, 'geteuid', return_value=0),
                  patch.object(probe.os, 'chown'),
                  patch.object(probe.resource, 'setrlimit'),
                  patch.object(probe.socket, 'socket', return_value=MagicMock()),
                  patch.object(probe.signal, 'signal'),
                  patch.object(probe, 'device_driver', side_effect=['vfio-pci', 'r8169']),
                  patch.object(probe, 'command', side_effect=command)):
                with self.assertRaisesRegex(RuntimeError, 'injected partial bind failure'):
                    probe.run(state)
            self.assertIn(('dpdk-devbind.py', '--bind=r8169', state['pci']), calls)
            self.assertTrue(any('original-connection' in call and 'up' in call for call in calls))
            summary = json.loads(next(Path(directory).rglob('summary.json')).read_text())
            self.assertTrue(summary['restored'])
            self.assertTrue(summary['driver_restored'])
            self.assertTrue(summary['network_restored'])
            self.assertEqual(summary['status'], 'INCOMPLETE')

    def test_restoration_waits_for_profile_then_retries_transient_activation_failure(self):
        attempts = []
        profile_checks = 0

        def command(*args, **_kwargs):
            nonlocal profile_checks
            if 'connection.uuid' in args:
                profile_checks += 1
                return '' if profile_checks == 1 else 'original-connection'
            if 'up' in args:
                attempts.append(args)
                if len(attempts) == 1:
                    raise RuntimeError('Device not registered yet')
            return ''

        with patch.object(probe, 'command', side_effect=command), patch.object(probe.time, 'sleep'):
            probe.restore_connection({'connection_uuid': 'original-connection', 'wired': 'enp2s0'})
        self.assertEqual(profile_checks, 3)
        self.assertEqual(len(attempts), 2)

    def test_already_reconnected_profile_needs_no_activation(self):
        def command(*args, **_kwargs):
            if 'connection.uuid' in args:
                return 'original-connection'
            if 'GENERAL.CON-UUID,GENERAL.STATE' in args:
                return 'original-connection\n100 (connected)'
            self.fail('Already connected interface must not be reactivated')

        with patch.object(probe, 'command', side_effect=command):
            probe.restore_connection({'connection_uuid': 'original-connection', 'wired': 'enp2s0'})

    def test_missing_profile_recovery_is_bounded(self):
        with (patch.object(probe, 'command', return_value=''),
              patch.object(probe.time, 'monotonic', side_effect=[0, 1, 31]),
              patch.object(probe.time, 'sleep')):
            with self.assertRaisesRegex(RuntimeError, 'Timed out restoring'):
                probe.restore_connection({'connection_uuid': 'missing', 'wired': 'enp2s0'})


if __name__ == '__main__':
    unittest.main()
