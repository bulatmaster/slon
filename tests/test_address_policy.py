import base64
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'network'))
from address_policy import AddressPolicy
import device_admin


def key(n):
    return 'ssh-ed25519 ' + base64.b64encode(b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + bytes([n]) * 32).decode()


class AddressPolicyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.sshd, self.firewall, self.keys, self.lock = (root / name for name in ('sshd', 'nft', 'keys', 'lock'))
        self.sshd.write_text('Port 2222\nAllowUsers alice@127.0.0.1 alice@192.168.1.3\n')
        self.firewall.write_text('table inet slon_lan {\ntcp dport 2222 ip saddr != { 192.168.1.3 } drop\n}\n')
        self.keys.write_text(key(1) + ' slon-device-' + 'a' * 32 + '\n')
        self.original = [self.sshd.read_text(), self.firewall.read_text(), self.keys.read_text()]
        self.fail = None
        self.policy = AddressPolicy(self.sshd, self.firewall, self.keys, self.lock, self.run_command)

    def run_command(self, command, input_text=None):
        if command[0] == '/usr/bin/ip':
            interfaces = [{'flags': ['UP'], 'addr_info': [{'family': 'inet', 'scope': 'global',
                           'local': '192.168.1.2', 'prefixlen': 24}]}]
            return subprocess.CompletedProcess(command, 0, stdout=json.dumps(interfaces))
        if self.fail and self.fail in command:
            self.fail = None
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0, stdout='')

    def test_existing_confirmed_device_adds_only_its_peer_address(self):
        self.assertTrue(self.policy.allow('alice', '192.168.1.4', key(1)))
        self.assertIn('alice@192.168.1.4', self.sshd.read_text())
        self.assertIn('192.168.1.3, 192.168.1.4', self.firewall.read_text())
        self.assertEqual(self.keys.read_text(), self.original[2])
        self.assertFalse(self.policy.allow('alice', '192.168.1.4', key(1)))
        self.assertFalse(self.policy.manager.journal.exists())

    def test_unconfirmed_key_or_nonlocal_peer_cannot_modify_policy(self):
        for peer, public_key in [('192.168.1.4', key(2)), ('192.168.2.4', key(1))]:
            with self.assertRaises(ValueError):
                self.policy.allow('alice', peer, public_key)
        self.assertEqual([self.sshd.read_text(), self.firewall.read_text(), self.keys.read_text()], self.original)

    def test_failure_after_file_changes_rolls_back_without_changing_keys(self):
        self.fail = 'kill'
        with self.assertRaises(subprocess.CalledProcessError):
            self.policy.allow('alice', '192.168.1.4', key(1))
        self.assertEqual([self.sshd.read_text(), self.firewall.read_text(), self.keys.read_text()], self.original)
        self.assertFalse(self.policy.manager.journal.exists())

    def test_failed_rollback_keeps_journal_for_later_retry(self):
        runner = self.policy.run
        def failing_reload(command, input_text=None):
            if command[0] == '/usr/bin/systemctl':
                raise subprocess.CalledProcessError(1, command)
            return runner(command, input_text)
        self.policy.run = failing_reload
        with self.assertRaises(subprocess.CalledProcessError):
            self.policy.allow('alice', '192.168.1.4', key(1))
        self.assertTrue(self.policy.manager.journal.exists())
        self.policy.run = runner
        self.assertTrue(self.policy.recover())
        self.assertEqual([self.sshd.read_text(), self.firewall.read_text(), self.keys.read_text()], self.original)
        self.assertFalse(self.policy.manager.journal.exists())

    def test_interrupted_transaction_recovers_and_preserves_unrelated_changes(self):
        new_sshd = self.original[0].replace('alice@192.168.1.3', 'alice@192.168.1.3 alice@192.168.1.4')
        new_firewall = self.original[1].replace('192.168.1.3 }', '192.168.1.3, 192.168.1.4 }')
        self.policy.manager._write_journal(dict(old_sshd=self.original[0], new_sshd=new_sshd,
            old_firewall=self.original[1], new_firewall=new_firewall))
        self.sshd.write_text(new_sshd)
        self.assertTrue(self.policy.recover())
        self.assertEqual([self.sshd.read_text(), self.firewall.read_text()], self.original[:2])
        self.policy.manager._write_journal(dict(old_sshd=self.original[0], new_sshd=new_sshd,
            old_firewall=self.original[1], new_firewall=new_firewall))
        self.firewall.write_text(self.original[1] + '# external update\n')
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.policy.recover()
        self.assertIn('external update', self.firewall.read_text())
        self.assertTrue(self.policy.manager.journal.exists())

    def test_device_helper_recovers_address_journal_before_reusing_policy(self):
        new_sshd = self.original[0].replace('alice@192.168.1.3', 'alice@192.168.1.3 alice@192.168.1.4')
        new_firewall = self.original[1].replace('192.168.1.3 }', '192.168.1.3, 192.168.1.4 }')
        self.policy.manager._write_journal(dict(old_sshd=self.original[0], new_sshd=new_sshd,
            old_firewall=self.original[1], new_firewall=new_firewall))
        self.sshd.write_text(new_sshd)
        manager = device_admin.EndpointManager(self.sshd, self.firewall, self.keys, self.run_command)
        with patch.object(device_admin, 'LOCK', self.lock):
            self.assertTrue(device_admin.recover_address(manager, reload_sshd=False))
        self.assertEqual(self.sshd.read_text(), self.original[0])
        self.assertFalse(self.policy.manager.journal.exists())
