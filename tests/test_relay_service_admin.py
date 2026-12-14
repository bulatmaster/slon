import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
import subprocess
import tempfile
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'network'))
import relay_service_admin as admin


class RelayServiceAdminTest(unittest.TestCase):
    def test_service_uses_unprivileged_account_and_encrypted_credential(self):
        account = SimpleNamespace(pw_name='alice', pw_dir='/home/alice')
        text = admin.service_text(account, 'a'*20, Path('/home/alice/profile.json'),
                                  Path('/home/alice/runtime'), Path('/etc/credstore.encrypted/test.cred'))
        self.assertIn('User=alice', text)
        self.assertIn('Environment="SLON_RELAY_STANDBY=1"', text)
        self.assertIn('LoadCredentialEncrypted="slon-relay-password:/etc/credstore.encrypted/test.cred"', text)
        self.assertIn('ExecStart="/usr/bin/python3" "/home/alice/runtime/network/tunnel.py"', text)
        self.assertNotIn('secret-password', text)
        self.assertIn('WantedBy=multi-user.target', text)

    def test_key_only_service_does_not_load_a_password(self):
        account = SimpleNamespace(pw_name='alice', pw_dir='/home/alice')
        text = admin.service_text(account, 'b'*20, Path('/home/alice/profile.json'),
                                  Path('/home/alice/runtime'), None)
        self.assertNotIn('LoadCredentialEncrypted=', text)
        with self.assertRaises(ValueError):
            admin.quote('/tmp/injected\nUser=root')

    def test_retiring_does_not_stop_a_running_tunnel(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'unit'
            original = admin.MARKER + '[Service]\nRestart=always\n'
            path.write_text(original)
            calls = []
            def runner(args, **kwargs):
                calls.append(args)
                return subprocess.CompletedProcess(args, 0)
            admin.set_retired(path, 'slon-test.service', True, runner=runner)
            self.assertIn('Restart=no\n', path.read_text())
            self.assertTrue(any('disable' in command for command in calls))
            self.assertFalse(any('--now' in command or 'stop' in command or 'restart' in command for command in calls))
            admin.set_retired(path, 'slon-test.service', False, runner=runner)
            self.assertEqual(path.read_text(), original)

    def test_retire_rolls_back_configuration_on_systemd_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'unit'
            original = admin.MARKER + '[Service]\nRestart=always\n'
            path.write_text(original)
            calls = []
            def runner(args, **kwargs):
                calls.append(args)
                if 'disable' in args:
                    raise subprocess.CalledProcessError(1, args)
                return subprocess.CompletedProcess(args, 0)
            with self.assertRaises(subprocess.CalledProcessError):
                admin.set_retired(path, 'slon-test.service', True, runner=runner)
            self.assertEqual(path.read_text(), original)
            self.assertTrue(any('enable' in command for command in calls))

    def test_broken_tpm_falls_back_to_systemd_host_key(self):
        calls = []
        def runner(args, **kwargs):
            calls.append(args)
            if len(calls) == 1:
                raise subprocess.CalledProcessError(1, args)
            return subprocess.CompletedProcess(args, 0, stdout=b'encrypted')
        self.assertEqual(admin.encrypt_password('synthetic', runner=runner), b'encrypted')
        self.assertIn('--with-key=host', calls[1])


if __name__ == '__main__':
    unittest.main()
