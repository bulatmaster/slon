"""Exercise a cold Flutter tmux startup without a legacy sidebar pane."""
import os
from pathlib import Path
import pty
import subprocess
import tempfile
import time
import unittest
import uuid


class FlutterTabbyStartupTest(unittest.TestCase):
    def test_tabby_starts_and_attaches_without_creating_sidebar(self):
        repo = Path(__file__).resolve().parents[1]
        plugin = Path.home() / '.local/share/agent-terminal/tabby'
        if not (plugin / 'bin/tabby').is_file():
            self.skipTest('installed Tabby is unavailable')
        token = 'slon-sidebar-test-' + uuid.uuid4().hex[:10]
        env = dict(os.environ, HOME=str(Path.home()), TABBY_RUNTIME_PREFIX=token + '-',
                   TABBY_CONFIG_DIR=str(Path.home() / '.local/opt/slon-flutter/runtime/config/tabby'))
        env.pop('TMUX', None)
        env.pop('TMUX_PANE', None)
        def tmux(*args, check=True):
            return subprocess.run(['tmux', '-L', token, *args], env=env, text=True,
                                  capture_output=True, check=check, timeout=15)
        with tempfile.TemporaryDirectory(prefix='slon-sidebar-config-') as directory:
            config = Path(directory) / 'tmux.conf'
            contents = (repo / 'desktop/tmux.conf').read_text().replace('@SLON_HOME@/', str(Path.home()) + '/')
            config.write_text(contents.replace('@SLON_DESKTOP@', str(repo / 'desktop')))
            client = None
            master = slave = None
            try:
                startup = subprocess.Popen(['tmux', '-L', token, '-f', str(config), 'new-session',
                    '-d', '-s', 'projects', '-x', '100', '-y', '30', 'sleep 60'],
                    env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                started_by = time.monotonic() + 15
                while startup.poll() is None:
                    if time.monotonic() >= started_by:
                        startup.kill()
                        startup.wait(timeout=5)
                        self.fail('tmux startup timed out')
                    panes = tmux('list-panes', '-a', '-F', '#{pane_current_command}|#{pane_start_command}', check=False).stdout
                    self.assertNotIn('sidebar-renderer', panes)
                    self.assertNotIn('render sidebar', panes)
                    time.sleep(.02)
                error = startup.stderr.read().decode()
                startup.stderr.close()
                self.assertEqual(startup.returncode, 0, error)
                master, slave = pty.openpty()
                client = subprocess.Popen(['tmux', '-L', token, 'attach-session', '-t', 'projects'],
                                          stdin=slave, stdout=slave, stderr=slave, env=env)
                daemon_socket = Path('/tmp') / (token + '-tabby-daemon-$0.sock')
                deadline = time.monotonic() + 10
                created = False
                while time.monotonic() < deadline:
                    panes = tmux('list-panes', '-a', '-F', '#{pane_current_command}|#{pane_start_command}').stdout
                    self.assertNotIn('sidebar-renderer', panes)
                    self.assertNotIn('render sidebar', panes)
                    if daemon_socket.exists() and not created:
                        tmux('new-window', '-d', '-t', 'projects:', 'sleep 60')
                        created = True
                    if created and time.monotonic() > deadline - 5:
                        break
                    time.sleep(.1)
                self.assertTrue(created, 'Tabby daemon did not start')
                self.assertEqual(len(tmux('list-windows', '-t', 'projects').stdout.splitlines()), 2)
            finally:
                if client is not None and client.poll() is None:
                    client.terminate()
                    client.wait(timeout=5)
                if master is not None:
                    os.close(master)
                if slave is not None:
                    os.close(slave)
                tmux('kill-server', check=False)
