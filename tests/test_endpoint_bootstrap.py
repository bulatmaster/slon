import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'network'))
import install


class EndpointBootstrapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'etc/ssh').mkdir(parents=True)
        (self.root / 'etc/systemd/system').mkdir(parents=True)
        self.calls = []
        self.fail = None
        self.stop_fails = False
        self.private = b'-----BEGIN OPENSSH PRIVATE KEY-----\nsynthetic\n'

    def runner(self, args, **kwargs):
        self.calls.append(args)
        if self.fail and self.fail in args:
            raise subprocess.CalledProcessError(1, args)
        if self.stop_fails and 'disable' in args:
            raise subprocess.CalledProcessError(1, args)
        if args[:2] == ['/usr/bin/systemctl', 'is-active'] and '--quiet' in args and not kwargs.get('check'):
            return subprocess.CompletedProcess(args, 3, stdout=b'', stderr=b'')
        if args[:2] == ['/usr/bin/systemctl', 'show']:
            return subprocess.CompletedProcess(args, 0, stdout=b'not-found\n', stderr=b'')
        if args[:4] == ['/usr/bin/nft', '-j', 'list', 'tables']:
            return subprocess.CompletedProcess(args, 0, stdout=b'{"nftables": []}', stderr=b'')
        return subprocess.CompletedProcess(args, 0, stdout=b'', stderr=b'')

    def bootstrap(self):
        return install.bootstrap_fresh_endpoint('alice', self.root / 'home', self.root / 'repo',
            system_root=self.root, runner=self.runner, key_loader=lambda *_: self.private, owner_uid=os.getuid())

    def test_creates_loopback_only_endpoint_and_empty_authorizations(self):
        self.assertTrue(self.bootstrap())
        sshd = (self.root / 'etc/ssh/sshd_config_slon').read_text()
        firewall = (self.root / 'etc/ssh/slon-lan.nft').read_text()
        self.assertIn('AllowUsers alice@127.0.0.1\n', sshd)
        self.assertIn('ExposeAuthInfo yes\n', sshd)
        self.assertIn('{ 127.0.0.1 }', firewall)
        self.assertEqual((self.root / 'etc/ssh/slon_phone_authorized_keys').read_text(), '')
        self.assertEqual((self.root / 'etc/ssh/slon_host_ed25519_key').stat().st_mode & 0o777, 0o600)
        self.assertFalse((self.root / 'etc/systemd/system/caravan-reverse-ssh.service').exists())
        self.assertTrue(any('enable' in call for call in self.calls))

    def test_validation_failure_does_not_create_files(self):
        self.fail = '-t'
        with self.assertRaises(subprocess.CalledProcessError):
            self.bootstrap()
        self.assertEqual(list((self.root / 'etc/ssh').iterdir()), [])
        self.assertEqual(list((self.root / 'etc/systemd/system').iterdir()), [])

    def test_failed_service_start_rolls_back_created_files(self):
        self.fail = 'enable'
        with self.assertRaises(subprocess.CalledProcessError):
            self.bootstrap()
        self.assertEqual(list((self.root / 'etc/ssh').iterdir()), [])
        self.assertEqual(list((self.root / 'etc/systemd/system').iterdir()), [])
        self.assertTrue(any('disable' in call for call in self.calls))

    def test_failed_stop_keeps_files_for_safe_recovery(self):
        self.fail = 'enable'
        self.stop_fails = True
        with self.assertRaisesRegex(RuntimeError, 'files retained'):
            self.bootstrap()
        self.assertTrue((self.root / 'etc/ssh/sshd_config_slon').exists())
        self.assertTrue((self.root / 'etc/systemd/system/slon-lan-ssh.service').exists())

    def test_partial_installation_is_never_overwritten(self):
        existing = self.root / 'etc/ssh/slon_phone_authorized_keys'
        existing.write_text('existing key\n')
        with self.assertRaisesRegex(ValueError, 'partial'):
            self.bootstrap()
        self.assertEqual(existing.read_text(), 'existing key\n')
        self.assertFalse(self.calls)

    def test_setup_errors_do_not_include_command_output(self):
        error = subprocess.CalledProcessError(1, ['/usr/bin/sshd', '-t'], stderr=b'synthetic secret')
        self.assertEqual(install.setup_error_code(error), 'sshd_failure')
        self.assertEqual(install.setup_error_code(ValueError('Existing or partial SLON endpoint')), 'existing_endpoint')
        self.assertEqual(install.setup_error_code(RuntimeError('files retained')), 'rollback_incomplete')


if __name__ == '__main__':
    unittest.main()
