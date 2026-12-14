import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'network'))
import install


class AddressSetupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'etc/ssh').mkdir(parents=True)
        (self.root / 'etc/systemd/system').mkdir(parents=True)
        self.interfaces = [{'ifname': 'wlan0', 'flags': ['UP'], 'addr_info': [
            {'family': 'inet', 'scope': 'global', 'local': '192.168.1.2', 'prefixlen': 24}]}]
        self.calls = []
        self.fail = None
        self.stop_fails = False
        self.already_active = False
        self.enabled = False

    def runner(self, command, **kwargs):
        self.calls.append(command)
        if self.fail and self.fail in command:
            raise subprocess.CalledProcessError(1, command)
        if self.stop_fails and 'disable' in command:
            raise subprocess.CalledProcessError(1, command)
        if 'enable' in command:
            self.enabled = True
        if 'disable' in command:
            self.enabled = False
        if 'show' in command:
            return subprocess.CompletedProcess(command, 0, stdout=b'not-found\n')
        if 'is-enabled' in command:
            state = b'enabled\n' if self.enabled else b'disabled\n' if self.already_active else b'not-found\n'
            return subprocess.CompletedProcess(command, 0 if self.enabled else 1, stdout=state)
        if 'is-active' in command and 'slon-address-recovery.service' in command and not kwargs.get('check'):
            return subprocess.CompletedProcess(command, 0 if self.already_active else 3, stdout=b'')
        return subprocess.CompletedProcess(command, 0, stdout=b'')

    def setup_service(self):
        return install.bootstrap_address_recovery('alice', '192.168.1.2', self.interfaces,
            system_root=self.root, runner=self.runner, owner_uid=os.getuid())

    def test_selects_unique_active_interface(self):
        self.assertEqual(install.recovery_interface('192.168.1.2', self.interfaces), 'wlan0')
        for value in ('0.0.0.0', '192.168.1.9', '::1'):
            with self.assertRaises(ValueError):
                install.recovery_interface(value, self.interfaces)
        self.interfaces.append({**self.interfaces[0], 'ifname': 'eth0'})
        with self.assertRaises(ValueError):
            install.recovery_interface('192.168.1.2', self.interfaces)

    def test_installs_fresh_and_accepts_identical_running_installation(self):
        self.assertTrue(self.setup_service())
        config = self.root / 'etc/ssh/slon-address-recovery.json'
        unit = self.root / 'etc/systemd/system/slon-address-recovery.service'
        self.assertEqual(json.loads(config.read_text()), {'user': 'alice', 'interface': 'wlan0'})
        self.assertIn('address_service.py', unit.read_text())
        self.already_active = True
        self.assertFalse(self.setup_service())

    def test_failed_start_rolls_back_without_touching_other_files(self):
        foreign = self.root / 'etc/ssh/existing'
        foreign.write_text('keep')
        self.fail = 'enable'
        with self.assertRaises(subprocess.CalledProcessError):
            self.setup_service()
        self.assertEqual(foreign.read_text(), 'keep')
        self.assertFalse((self.root / 'etc/ssh/slon-address-recovery.json').exists())
        self.assertFalse((self.root / 'etc/systemd/system/slon-address-recovery.service').exists())

    def test_existing_running_service_restores_persistent_autostart(self):
        self.setup_service()
        self.already_active, self.enabled = True, False
        self.assertFalse(self.setup_service())
        self.assertTrue(self.enabled)
        self.assertIn(['/usr/bin/systemctl', 'enable', 'slon-address-recovery.service'], self.calls)

    def test_existing_service_does_not_change_unknown_systemd_state(self):
        self.setup_service()
        self.already_active = True
        original = self.runner
        def disconnected(command, **kwargs):
            if 'is-enabled' in command:
                return subprocess.CompletedProcess(command, 1, stdout=b'', stderr=b'no systemd')
            return original(command, **kwargs)
        with self.assertRaisesRegex(ValueError, 'enabled at boot'):
            install.bootstrap_address_recovery('alice', '192.168.1.2', self.interfaces,
                system_root=self.root, runner=disconnected, owner_uid=os.getuid())

    def test_fresh_setup_rolls_back_if_autostart_cannot_be_confirmed(self):
        original = self.runner
        def uncertain(command, **kwargs):
            if 'is-enabled' in command:
                return subprocess.CompletedProcess(command, 1, stdout=b'', stderr=b'no systemd')
            return original(command, **kwargs)
        with self.assertRaisesRegex(ValueError, 'enabled at boot'):
            install.bootstrap_address_recovery('alice', '192.168.1.2', self.interfaces,
                system_root=self.root, runner=uncertain, owner_uid=os.getuid())
        self.assertIn(['/usr/bin/systemctl', 'disable', '--now', 'slon-address-recovery.service'], self.calls)
        self.assertFalse((self.root / 'etc/ssh/slon-address-recovery.json').exists())
        self.assertFalse((self.root / 'etc/systemd/system/slon-address-recovery.service').exists())

    def test_uncertain_stop_retains_files_and_partial_install_is_never_overwritten(self):
        self.fail, self.stop_fails = 'enable', True
        with self.assertRaisesRegex(RuntimeError, 'files retained'):
            self.setup_service()
        config = self.root / 'etc/ssh/slon-address-recovery.json'
        self.assertTrue(config.exists())
        config.write_text('foreign')
        with self.assertRaisesRegex(ValueError, 'changed during recovery'):
            self.setup_service()
        self.assertEqual(config.read_text(), 'foreign')

    def test_interrupted_setup_removes_only_matching_partial_files(self):
        config = self.root / 'etc/ssh/slon-address-recovery.json'
        unit = self.root / 'etc/systemd/system/slon-address-recovery.service'
        journal = config.with_name(config.name + '.install-journal')
        expected = '{"user":"alice","interface":"wlan0"}\n'
        definition = (install.HERE / unit.name).read_text()
        journal.write_text(json.dumps({'config': expected, 'unit': definition}))
        journal.chmod(0o600)
        config.write_text(expected)
        self.assertTrue(install.recover_address_setup(config, unit, runner=self.runner, owner_uid=os.getuid()))
        self.assertFalse(config.exists())
        self.assertFalse(journal.exists())

    def test_interrupted_but_active_and_enabled_setup_is_retained(self):
        config = self.root / 'etc/ssh/slon-address-recovery.json'
        unit = self.root / 'etc/systemd/system/slon-address-recovery.service'
        journal = config.with_name(config.name + '.install-journal')
        expected = '{"user":"alice","interface":"wlan0"}\n'
        definition = (install.HERE / unit.name).read_text()
        config.write_text(expected)
        unit.write_text(definition)
        journal.write_text(json.dumps({'config': expected, 'unit': definition}))
        journal.chmod(0o600)
        self.already_active, self.enabled = True, True
        self.assertTrue(install.recover_address_setup(config, unit, runner=self.runner, owner_uid=os.getuid()))
        self.assertTrue(config.exists())
        self.assertTrue(unit.exists())
        self.assertFalse(journal.exists())

    def test_unknown_systemd_state_preserves_journal_and_files(self):
        config = self.root / 'etc/ssh/slon-address-recovery.json'
        unit = self.root / 'etc/systemd/system/slon-address-recovery.service'
        journal = config.with_name(config.name + '.install-journal')
        expected = '{"user":"alice","interface":"wlan0"}\n'
        definition = (install.HERE / unit.name).read_text()
        config.write_text(expected)
        unit.write_text(definition)
        journal.write_text(json.dumps({'config': expected, 'unit': definition}))
        journal.chmod(0o600)
        def disconnected(command, **kwargs):
            if 'is-active' in command:
                return subprocess.CompletedProcess(command, 1, stdout=b'', stderr=b'no systemd')
            return self.runner(command, **kwargs)
        with self.assertRaisesRegex(ValueError, 'Cannot determine'):
            install.recover_address_setup(config, unit, runner=disconnected, owner_uid=os.getuid())
        self.assertTrue(journal.exists())
        self.assertEqual(config.read_text(), expected)
        self.assertEqual(unit.read_text(), definition)
