import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).parents[1] / 'app/tool/migrate-linux.py'
TABBY = Path(__file__).parents[1] / 'app/tool/install-tabby-config.py'


class InstallMigrationTest(unittest.TestCase):
    def test_tabby_settings_are_seeded_once_and_preserved_on_update(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old = root / 'old-config'
            old.write_text('groups: [original]\n')
            default = root / 'default'
            default.write_text('groups: [default]\n')
            runtime = root / 'runtime'
            def install():
                subprocess.run([sys.executable, str(TABBY), str(runtime), str(old), str(default)], check=True)
            install()
            saved = runtime / 'config/tabby/config.yaml'
            self.assertEqual(saved.read_text(), 'groups: [original]\n')
            saved.write_text('groups: [user-changes]\n')
            old.write_text('groups: [stale]\n')
            install()
            self.assertEqual(saved.read_text(), 'groups: [user-changes]\n')
            old.unlink()
            other = root / 'new-runtime'
            subprocess.run([sys.executable, str(TABBY), str(other), str(old), str(default)], check=True)
            self.assertEqual((other / 'config/tabby/config.yaml').read_text(), 'groups: [default]\n')

    def test_existing_ssh_and_memory_timer_move_to_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            source = home / 'source'
            units = source / 'desktop/systemd'
            units.mkdir(parents=True)
            (units / 'agent-terminal-memory-cleanup.service').write_text('ExecStart=/usr/bin/python3 /old/desktop/memory.py cleanup\n')
            (units / 'agent-terminal-memory-cleanup.timer').write_text('[Timer]\nOnUnitActiveSec=30\n')
            user = home / '.config/systemd/user'
            (user / 'timers.target.wants').mkdir(parents=True)
            for name in ('agent-terminal-memory-cleanup.service', 'agent-terminal-memory-cleanup.timer'):
                (user / name).symlink_to(units / name)
            (user / 'timers.target.wants/agent-terminal-memory-cleanup.timer').symlink_to(units / 'agent-terminal-memory-cleanup.timer')
            ssh = home / '.ssh'
            ssh.mkdir()
            keys = ssh / 'authorized_keys'
            original = f'command="/usr/bin/python3 {source}/server/slon.py" ssh-ed25519 TEST\nssh-ed25519 OTHER\n'
            keys.write_text(original)
            keys.chmod(0o600)
            runtime = home / 'runtime'
            subprocess.run([sys.executable, str(SCRIPT), str(runtime), str(source)],
                           env=dict(os.environ, HOME=str(home), SLON_SKIP_SYSTEMD='1'), check=True)
            self.assertIn(str(runtime / 'server/slon.py'), keys.read_text())
            self.assertTrue(keys.read_text().endswith('ssh-ed25519 OTHER\n'))
            self.assertEqual((ssh / 'authorized_keys.slon-backup').read_text(), original)
            self.assertEqual(keys.stat().st_mode & 0o777, 0o600)
            self.assertFalse((user / 'agent-terminal-memory-cleanup.service').is_symlink())
            self.assertIn('/runtime/server/memory.py cleanup', (user / 'agent-terminal-memory-cleanup.service').read_text())
            self.assertEqual((user / 'timers.target.wants/agent-terminal-memory-cleanup.timer').resolve(),
                             (user / 'agent-terminal-memory-cleanup.timer').resolve())
