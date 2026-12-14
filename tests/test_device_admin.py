import base64
import fcntl
import io
import json
import os
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import shutil
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'network'))
import device_admin


def key(n):
    return 'ssh-ed25519 ' + base64.b64encode(b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + bytes([n]) * 32).decode()


class AdminTest(unittest.TestCase):
    def test_real_nft_and_sshd_validation_in_private_namespaces(self):
        unshare = shutil.which('unshare')
        if not unshare or not all(shutil.which(name) for name in ('ip', 'nft', 'sshd', 'mount', 'ssh-keygen')):
            self.skipTest('network namespace tools unavailable')
        if not Path('/usr/share/empty.sshd').is_dir():
            self.skipTest('sshd privilege-separation path unavailable')
        probe = subprocess.run([unshare, '-Urnm', 'sh', '-c',
                                'ip link add slon-test-probe type dummy && nft list tables'], capture_output=True)
        if probe.returncode:
            self.skipTest('private user, network and mount namespaces unavailable')
        # A running sshd also needs mapped system UIDs and permission to set
        # supplementary groups. Keep the existing nft checks on systems that
        # only support a single mapped user ID.
        mapped = subprocess.run([unshare, '-Urnm', '--map-auto', 'sh', '-c',
                                 'test "$(cat /proc/self/setgroups)" = allow'], capture_output=True)
        args = [unshare, '-Urnm'] + (['--map-auto'] if mapped.returncode == 0 else [])
        env = dict(os.environ, SLON_TEST_MAPPED_IDS='1' if mapped.returncode == 0 else '0')
        fixture = Path(__file__).parent / 'fixtures/isolated_device_admin.py'
        result = subprocess.run([*args, sys.executable, str(fixture)],
                                text=True, capture_output=True, timeout=30, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('checks passed', result.stdout)
        if mapped.returncode == 0:
            self.assertIn('Real SSH login succeeded only after verified address recovery.', result.stdout)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.sshd = root / 'sshd'
        self.firewall = root / 'firewall'
        self.keys = root / 'keys'
        self.sshd.write_text('Port 2222\nAllowUsers alice@127.0.0.1 alice@192.168.1.3\n')
        self.firewall.write_text('table inet slon_lan {\ntcp dport 2222 ip saddr != { 192.168.1.3 } drop\n}\n')
        self.keys.write_text(key(1) + ' existing\n')
        self.original = [p.read_text() for p in (self.sshd, self.firewall, self.keys)]
        self.calls = []
        self.failure = None
        self.failed = False
        self.manager = device_admin.EndpointManager(self.sshd, self.firewall, self.keys, self.run_command)
        account = patch.object(device_admin.pwd, 'getpwnam', return_value=SimpleNamespace(pw_dir=str(root)))
        account.start()
        self.addCleanup(account.stop)

    def run_command(self, command, input_text=None):
        self.calls.append((command, input_text))
        if command[0] == '/usr/bin/ip':
            info = [{'flags': ['UP'], 'addr_info': [{'family': 'inet', 'scope': 'global',
                     'local': '192.168.1.2', 'prefixlen': 24}]}]
            return subprocess.CompletedProcess(command, 0, stdout=json.dumps(info))
        if self.failure and self.failure in command and not self.failed:
            self.failed = True
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0, stdout='')

    def test_registration_and_revocation_preserve_other_keys(self):
        self.manager.register('alice', 'a' * 32, key(2), '192.168.1.4')
        self.assertIn('alice@192.168.1.4', self.sshd.read_text())
        self.assertIn('192.168.1.3, 192.168.1.4', self.firewall.read_text())
        self.assertIn(key(2), self.keys.read_text())
        self.manager.revoke('a' * 32)
        self.assertEqual(self.keys.read_text(), self.original[2])
        self.assertNotIn('192.168.1.4', self.sshd.read_text())
        self.assertNotIn('192.168.1.4', self.firewall.read_text())
        self.assertIn('192.168.1.3', self.firewall.read_text())
        self.assertIn('ExposeAuthInfo yes', self.sshd.read_text())

    def test_cancel_keeps_previously_allowed_shared_address(self):
        self.manager.register('alice', 'a' * 32, key(2), '192.168.1.3')
        self.manager.revoke('a' * 32)
        self.assertIn('alice@192.168.1.3', self.sshd.read_text())
        self.assertIn('192.168.1.3', self.firewall.read_text())

    def test_confirmed_device_keeps_its_address_after_revocation(self):
        self.manager.register('alice', 'a' * 32, key(2), '192.168.1.4')
        self.manager.commit('a' * 32)
        self.manager.revoke('a' * 32)
        self.assertIn('alice@192.168.1.4', self.sshd.read_text())
        self.assertNotIn('slon-device-' + 'a' * 32, self.keys.read_text())

    def test_cancel_reload_failure_preserves_working_network(self):
        self.manager.register('alice', 'a' * 32, key(2), '192.168.1.4')
        expected = [self.sshd.read_text(), self.firewall.read_text()]
        self.failure = 'kill'
        with self.assertRaises(subprocess.CalledProcessError):
            self.manager.revoke('a' * 32)
        self.assertEqual([self.sshd.read_text(), self.firewall.read_text()], expected)
        self.assertNotIn('slon-pending-' + 'a' * 32, self.keys.read_text())

    def test_cancel_does_not_overwrite_unexpected_network_changes(self):
        self.manager.register('alice', 'a' * 32, key(2), '192.168.1.4')
        self.firewall.write_text(self.firewall.read_text() + '# external update\n')
        with self.assertRaisesRegex(ValueError, 'changed during pairing'):
            self.manager.revoke('a' * 32)
        self.assertIn('# external update', self.firewall.read_text())
        self.assertNotIn('slon-pending-' + 'a' * 32, self.keys.read_text())

    def test_interrupted_pairing_is_recovered_by_next_helper(self):
        self.manager.register('alice', 'a' * 32, key(2), '192.168.1.4')
        self.assertTrue(self.manager.journal.exists())
        restarted = device_admin.EndpointManager(self.sshd, self.firewall, self.keys, self.run_command)
        self.assertTrue(restarted.recover())
        self.assertFalse(restarted.journal.exists())
        self.assertNotIn('192.168.1.4', self.sshd.read_text())
        self.assertNotIn('192.168.1.4', self.firewall.read_text())
        self.assertNotIn('slon-pending-' + 'a' * 32, self.keys.read_text())
        self.assertIn('192.168.1.3', self.firewall.read_text())

    def test_boot_recovery_does_not_reload_a_service_that_has_not_started(self):
        self.manager.register('alice', 'a' * 32, key(2), '192.168.1.4')
        self.calls.clear()
        restarted = device_admin.EndpointManager(self.sshd, self.firewall, self.keys, self.run_command)
        self.assertTrue(restarted.recover(reload_sshd=False))
        self.assertFalse(any(command[0] == '/usr/bin/systemctl' for command, _ in self.calls))
        self.assertNotIn('192.168.1.4', self.firewall.read_text())

    def test_boot_recovers_address_before_pairing_without_service_reload(self):
        order = []
        with patch.object(device_admin.os, 'geteuid', return_value=0), \
             patch.object(device_admin, 'LOCK', self.keys.parent / 'helper.lock'), \
             patch.object(device_admin, 'EndpointManager', return_value=self.manager), \
             patch.object(device_admin, 'recover_address', side_effect=lambda *a, **k: order.append(('address', k))), \
             patch.object(self.manager, 'recover', side_effect=lambda **k: order.append(('pairing', k))), \
             patch.object(sys, 'argv', ['device_admin.py', '--recover-offline']):
            device_admin.main()
        self.assertEqual(order, [('address', {'reload_sshd': False}), ('pairing', {'reload_sshd': False})])

    def test_online_recovery_respects_live_pairing_lock_and_reloads_after_release(self):
        lock_path = self.keys.parent / 'helper.lock'
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        order = []
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch.object(device_admin.os, 'geteuid', return_value=0), \
                 patch.object(device_admin, 'LOCK', lock_path), \
                 patch.object(device_admin, 'EndpointManager', return_value=self.manager), \
                 patch.object(device_admin, 'recover_address', side_effect=lambda *a, **k: order.append(('address', k))), \
                 patch.object(self.manager, 'recover', side_effect=lambda **k: order.append(('pairing', k))), \
                 patch.object(sys, 'argv', ['device_admin.py', '--recover-online']):
                device_admin.main()
                self.assertEqual(order, [])
                fcntl.flock(fd, fcntl.LOCK_UN)
                device_admin.main()
            self.assertEqual(order, [('address', {'reload_sshd': True}), ('pairing', {'reload_sshd': True})])
        finally:
            os.close(fd)

    def test_boot_recovery_does_not_deadlock_first_installation_lock(self):
        lock_path = self.keys.parent / 'helper.lock'
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch.object(device_admin.os, 'geteuid', return_value=0), \
                 patch.object(device_admin, 'LOCK', lock_path), \
                 patch.object(device_admin, 'EndpointManager', return_value=self.manager), \
                 patch.object(sys, 'argv', ['device_admin.py', '--recover-offline']):
                device_admin.main()
                self.manager.journal.write_text('{}')
                with self.assertRaisesRegex(ValueError, 'already in progress'):
                    device_admin.main()
                self.manager.journal.unlink()
                device_admin.address_journal(self.manager).write_text('{}')
                with self.assertRaisesRegex(ValueError, 'already in progress'):
                    device_admin.main()
        finally:
            os.close(fd)

    def test_recovery_keeps_confirmed_device_if_commit_was_interrupted(self):
        self.manager.register('alice', 'a' * 32, key(2), '192.168.1.4')
        device_admin.AuthorizedDevices(self.keys).commit('a' * 32)
        restarted = device_admin.EndpointManager(self.sshd, self.firewall, self.keys, self.run_command)
        self.assertTrue(restarted.recover())
        self.assertFalse(restarted.journal.exists())
        self.assertIn('slon-device-' + 'a' * 32, self.keys.read_text())
        self.assertIn('192.168.1.4', self.firewall.read_text())

    def test_recovery_retries_failed_rollback_without_removing_other_addresses(self):
        self.manager.register('alice', 'a' * 32, key(2), '192.168.1.4')
        self.failure = 'kill'
        with self.assertRaises(subprocess.CalledProcessError):
            self.manager.revoke('a' * 32)
        self.assertTrue(self.manager.journal.exists())
        restarted = device_admin.EndpointManager(self.sshd, self.firewall, self.keys, self.run_command)
        self.assertTrue(restarted.recover())
        self.assertNotIn('192.168.1.4', self.firewall.read_text())
        self.assertIn('192.168.1.3', self.firewall.read_text())
        self.assertFalse(restarted.journal.exists())

    def test_cancel_registration_recovers_transient_firewall_failure(self):
        self.manager.register('alice', 'a' * 32, key(2), '192.168.1.4')
        self.failure = 'kill'
        device_admin.cancel_registration(self.manager, 'a' * 32)
        self.assertNotIn('a' * 32, self.keys.read_text())
        self.assertNotIn('192.168.1.4', self.firewall.read_text())
        self.assertIn('192.168.1.3', self.firewall.read_text())
        self.assertFalse(self.manager.journal.exists())

    def test_cancel_registration_reports_failure_when_recovery_fails(self):
        self.manager.register('alice', 'a' * 32, key(2), '192.168.1.4')
        self.failure = 'kill'
        with patch.object(self.manager, 'recover', side_effect=OSError('still unavailable')):
            with self.assertRaisesRegex(OSError, 'still unavailable'):
                device_admin.cancel_registration(self.manager, 'a' * 32)
        self.assertNotIn('a' * 32, self.keys.read_text())
        self.assertTrue(self.manager.journal.exists())

    def test_recovery_refuses_to_overwrite_unrelated_changes(self):
        self.manager.register('alice', 'a' * 32, key(2), '192.168.1.4')
        self.firewall.write_text(self.firewall.read_text() + '# external update\n')
        restarted = device_admin.EndpointManager(self.sshd, self.firewall, self.keys, self.run_command)
        with self.assertRaisesRegex(ValueError, 'changed during pairing'):
            restarted.recover()
        self.assertTrue(restarted.journal.exists())
        self.assertIn('# external update', self.firewall.read_text())
        self.assertIn('slon-pending-' + 'a' * 32, self.keys.read_text())

    def test_recovery_rejects_symlink_or_readable_journal(self):
        self.manager.journal.symlink_to(self.keys)
        with self.assertRaisesRegex(ValueError, 'Unsafe pairing recovery journal'):
            self.manager.recover()
        self.manager.journal.unlink()
        self.manager.register('alice', 'a' * 32, key(2), '192.168.1.4')
        self.manager.journal.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'Unsafe pairing recovery journal'):
            self.manager.recover()
        self.assertIn('slon-pending-' + 'a' * 32, self.keys.read_text())

    def test_device_revocation_is_not_blocked_by_a_damaged_recovery_journal(self):
        device_admin.AuthorizedDevices(self.keys).add('a' * 32, key(2))
        self.manager.journal.symlink_to(self.keys)
        device_admin.address_journal(self.manager).symlink_to(self.keys)
        request = json.dumps({'action': 'revoke', 'id': 'a' * 32}) + '\n'
        stdin = io.TextIOWrapper(io.BytesIO(request.encode()))
        with patch.object(device_admin.os, 'geteuid', return_value=0), \
             patch.dict(device_admin.os.environ, {'PKEXEC_UID': '1000'}), \
             patch.object(device_admin.pwd, 'getpwuid', return_value=SimpleNamespace(pw_name='alice')), \
             patch.object(device_admin, 'LOCK', self.keys.parent / 'helper.lock'), \
             patch.object(device_admin, 'EndpointManager', return_value=self.manager), \
             patch.object(sys, 'stdin', stdin), patch.object(sys, 'stdout', new_callable=io.StringIO):
            device_admin.main()
        self.assertNotIn('slon-device-' + 'a' * 32, self.keys.read_text())
        self.assertTrue(self.manager.journal.is_symlink())
        self.assertTrue(device_admin.address_journal(self.manager).is_symlink())

    def test_failure_after_writing_rolls_back_configuration(self):
        self.failure = 'kill'
        with self.assertRaises(subprocess.CalledProcessError):
            self.manager.register('alice', 'b' * 32, key(2), '192.168.1.4')
        self.assertEqual([p.read_text() for p in (self.sshd, self.firewall, self.keys)], self.original)

    def test_nonlocal_address_rejected_without_changes(self):
        with self.assertRaises(ValueError):
            self.manager.register('alice', 'c' * 32, key(2), '10.99.0.5')
        self.assertEqual([p.read_text() for p in (self.sshd, self.firewall, self.keys)], self.original)

    def test_duplicate_existing_key_cannot_gain_another_id(self):
        with self.assertRaises(ValueError):
            self.manager.register('alice', 'd' * 32, key(1), '192.168.1.4')
        self.assertEqual([p.read_text() for p in (self.sshd, self.firewall, self.keys)], self.original)

    def test_installed_server_command_and_auth_information_remain_separate(self):
        root = Path(self.directory.name)
        installed = root / '.local/opt/slon-flutter/runtime/server/slon.py'
        installed.parent.mkdir(parents=True)
        installed.touch()
        with self.sshd.open('a') as stream:
            stream.write('ForceCommand /usr/bin/python3 /old/server/slon.py\n')
        self.manager.register('alice', 'e' * 32, key(2), '192.168.1.4')
        self.assertIn(f'ForceCommand /usr/bin/python3 {installed}\nExposeAuthInfo yes\n', self.sshd.read_text())

    def test_helper_promotes_only_after_commit_and_revokes_on_eof(self):
        account = SimpleNamespace(pw_name='alice')
        for committed, n in ((True, 5), (False, 6)):
            device_id = str(n) * 32
            request = {'action': 'register', 'id': device_id, 'key': key(n), 'address': '192.168.1.4'}
            data = json.dumps(request) + '\n' + (json.dumps({'action': 'commit'}) + '\n' if committed else '')
            stdin = io.TextIOWrapper(io.BytesIO(data.encode()))
            with patch.object(device_admin.os, 'geteuid', return_value=0), \
                 patch.dict(device_admin.os.environ, {'PKEXEC_UID': '1000'}), \
                 patch.object(device_admin.pwd, 'getpwuid', return_value=account), \
                 patch.object(device_admin, 'LOCK', self.keys.parent / 'helper.lock'), \
                 patch.object(device_admin, 'EndpointManager', return_value=self.manager), \
                 patch.object(device_admin.select, 'select', return_value=([stdin], [], [])), \
                 patch.object(sys, 'stdin', stdin), patch.object(sys, 'stdout', new_callable=io.StringIO):
                device_admin.main()
            content = self.keys.read_text()
            if committed:
                self.assertIn('slon-device-' + device_id, content)
                self.assertNotIn('slon-pending-' + device_id, content)
            else:
                self.assertNotIn(device_id, content)

    def test_helper_acknowledges_cancellation_after_transient_failure_is_repaired(self):
        device_id = 'a' * 32
        request = {'action': 'register', 'id': device_id, 'key': key(2), 'address': '192.168.1.4'}
        stdin = io.TextIOWrapper(io.BytesIO((json.dumps(request) + '\n').encode()))
        def disconnected(*_args):
            self.failure = 'kill'
            return ([], [], [])
        owner_uid = os.geteuid()
        with patch.object(device_admin.os, 'geteuid', side_effect=[0, owner_uid]), \
             patch.dict(device_admin.os.environ, {'PKEXEC_UID': '1000'}), \
             patch.object(device_admin.pwd, 'getpwuid', return_value=SimpleNamespace(pw_name='alice')), \
             patch.object(device_admin, 'LOCK', self.keys.parent / 'helper.lock'), \
             patch.object(device_admin, 'EndpointManager', return_value=self.manager), \
             patch.object(device_admin, 'try_enable_address_recovery', return_value=False), \
             patch.object(device_admin.select, 'select', side_effect=disconnected), \
             patch.object(sys, 'stdin', stdin), patch.object(sys, 'stdout', new_callable=io.StringIO) as stdout:
            device_admin.main()
        self.assertTrue(json.loads(stdout.getvalue().splitlines()[-1])['cancelled'])
        self.assertNotIn(device_id, self.keys.read_text())
        self.assertNotIn('192.168.1.4', self.firewall.read_text())
        self.assertFalse(self.manager.journal.exists())

    def test_optional_address_service_failure_does_not_break_registration(self):
        runner = lambda args: subprocess.CompletedProcess(args, 0, stdout=json.dumps([
            {'ifname': 'wlan0', 'flags': ['UP'], 'addr_info': []}]))
        with patch('address_setup.bootstrap_address_recovery') as setup:
            self.assertTrue(device_admin.try_enable_address_recovery('alice', '192.168.1.2', runner))
            setup.assert_called_once()
        with patch('address_setup.bootstrap_address_recovery', side_effect=ValueError('not available')):
            self.assertFalse(device_admin.try_enable_address_recovery('alice', '192.168.1.2', runner))
        self.assertFalse(device_admin.try_enable_address_recovery('alice', None, runner))


if __name__ == '__main__':
    unittest.main()
