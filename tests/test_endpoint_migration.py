import subprocess
import sys
import tempfile
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'network'))
import install


class EndpointMigrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.installed = self.home / '.local/opt/slon-flutter/runtime/server/slon.py'
        self.installed.parent.mkdir(parents=True)
        self.installed.touch()
        self.config = self.home / 'sshd_config_slon'
        self.original = f'Port 2222\nForceCommand /usr/bin/python3 {self.home}/Projects/slon/server/slon.py\n'
        self.config.write_text(self.original)
        self.calls = []
        self.failure = None
        self.active = True

    def run_command(self, command, **kwargs):
        self.calls.append(command)
        if self.failure in command:
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0 if self.active or 'is-active' not in command else 3)

    def migrate(self):
        return install.migrate_endpoint_runtime(self.home, self.config, self.run_command)

    def test_validate_then_reload_and_noop_on_repeat(self):
        self.assertTrue(self.migrate())
        self.assertIn(f'ForceCommand /usr/bin/python3 {self.installed}\n', self.config.read_text())
        self.assertIn('ExposeAuthInfo yes\n', self.config.read_text())
        self.assertEqual([Path(c[0]).name for c in self.calls], ['sshd', 'systemctl', 'systemctl'])
        self.assertIn('--signal=HUP', self.calls[-1])
        self.assertFalse(self.migrate())

    def test_inactive_service_is_not_started(self):
        self.active = False
        self.assertTrue(self.migrate())
        self.assertEqual(len(self.calls), 2)

    def test_existing_runtime_enables_missing_or_disabled_auth_info(self):
        for directive in ('', 'ExposeAuthInfo no\n'):
            self.config.write_text(f'{directive}ForceCommand /usr/bin/python3 {self.installed}\n')
            self.calls.clear()
            self.assertTrue(self.migrate())
            self.assertIn('ExposeAuthInfo yes\n', self.config.read_text())
            self.assertEqual(len(self.calls), 3)

    def test_rejects_ambiguous_auth_info_and_conditional_config(self):
        for directive in ('ExposeAuthInfo no\nExposeAuthInfo yes\n', 'Match all\n', 'Include /tmp/other\n'):
            original = directive + f'ForceCommand /usr/bin/python3 {self.installed}\n'
            self.config.write_text(original)
            self.calls.clear()
            with self.assertRaises(ValueError):
                self.migrate()
            self.assertEqual(self.config.read_text(), original)
            self.assertFalse(self.calls)

    def test_invalid_configuration_is_unchanged(self):
        self.failure = '-t'
        with self.assertRaises(subprocess.CalledProcessError):
            self.migrate()
        self.assertEqual(self.config.read_text(), self.original)

    def test_failed_reload_restores_original(self):
        self.failure = 'kill'
        with self.assertRaises(subprocess.CalledProcessError):
            self.migrate()
        self.assertEqual(self.config.read_text(), self.original)

    def test_rejects_non_slon_or_external_command(self):
        self.config.write_text('ForceCommand /usr/bin/python3 /tmp/other/server/slon.py\n')
        with self.assertRaises(ValueError):
            self.migrate()
        self.assertFalse(self.calls)

    def test_service_migration_adds_boot_recovery_without_restart(self):
        unit = self.home / 'slon-lan-ssh.service'
        template = (Path(install.__file__).parent / 'slon-lan-ssh.service').read_text()
        line = 'ExecStartPre=/usr/bin/python3 /usr/local/lib/slon/device_admin.py --recover-offline\n'
        unit.write_text(template.replace(line, ''))
        self.assertTrue(install.migrate_endpoint_service(unit, self.run_command))
        self.assertEqual(unit.read_text(), template)
        self.assertTrue(any('daemon-reload' in command for command in self.calls))
        self.assertFalse(any('restart' in command or 'stop' in command for command in self.calls))
        self.assertFalse(install.migrate_endpoint_service(unit, self.run_command))

    def test_service_migration_preserves_custom_unit(self):
        unit = self.home / 'slon-lan-ssh.service'
        unit.write_text('[Service]\nExecStart=/custom\n')
        self.assertFalse(install.migrate_endpoint_service(unit, self.run_command))
        self.assertEqual(unit.read_text(), '[Service]\nExecStart=/custom\n')
        self.assertFalse(self.calls)

    def test_service_migration_restores_unit_on_reload_error(self):
        unit = self.home / 'slon-lan-ssh.service'
        template = (Path(install.__file__).parent / 'slon-lan-ssh.service').read_text()
        line = 'ExecStartPre=/usr/bin/python3 /usr/local/lib/slon/device_admin.py --recover-offline\n'
        original = template.replace(line, '')
        unit.write_text(original)
        self.failure = 'daemon-reload'
        with self.assertRaises(subprocess.CalledProcessError):
            install.migrate_endpoint_service(unit, self.run_command)
        self.assertEqual(unit.read_text(), original)


if __name__ == '__main__':
    unittest.main()
