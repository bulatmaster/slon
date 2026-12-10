"""Exercise native/terminal handoff against a disposable Tabby and tmux."""
import fcntl
import os
from pathlib import Path
import secrets
import subprocess
import struct
import tempfile
import termios
import time
import unittest

TABBY = Path(os.environ.get('TABBY_TEST_BIN', Path.home() / '.local/share/agent-terminal/tabby/bin/tabby'))
HELPER = Path(__file__).with_name('sidebar_mode.py')

class SidebarModeTest(unittest.TestCase):
    def test_new_window_skips_tui_only_in_native_mode(self):
        token = 'slon-new-window-test-' + secrets.token_hex(4)
        with tempfile.TemporaryDirectory(prefix='sidebar-new-window-', dir=Path.home() / '.cache/agent-terminal') as directory:
            def tmux(*args):
                return subprocess.run(['tmux', '-L', token, *args], check=True, text=True,
                                      capture_output=True, timeout=10).stdout.strip()
            try:
                tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'sleep 60')
                tmux('set-option', '-g', '@tabby_sidebar', 'enabled')
                socket_path = tmux('display-message', '-p', '#{socket_path}')
                pid = tmux('display-message', '-p', '#{pid}')
                env = dict(os.environ, TMUX=f'{socket_path},{pid},0', TABBY_CONFIG_DIR=directory,
                           TABBY_STATE_DIR=directory, TABBY_RUNTIME_PREFIX=token + '-')
                for native_mode in ('1', '0'):
                    with self.subTest(native_mode=native_mode):
                        tmux('set-option', '-g', '@slon_native_sidebar', native_mode)
                        result = subprocess.run([str(TABBY), 'new-window', '-session', '$0', '-print-id'],
                                                env=env, check=True, text=True, capture_output=True, timeout=15)
                        window = result.stdout.strip().splitlines()[-1]
                        panes = tmux('list-panes', '-t', window, '-F', '#{pane_start_command}')
                        self.assertEqual('render sidebar' in panes, native_mode == '0')
            finally:
                subprocess.run(['tmux', '-L', token, 'kill-server'], capture_output=True)

    def test_handoff_preserves_content_and_recreates_tui(self):
        token = 'slon-sidebar-test-' + secrets.token_hex(4)
        with tempfile.TemporaryDirectory(prefix='sidebar-mode-', dir=Path.home() / '.cache/agent-terminal') as directory:
            root = Path(directory)
            (root / 'config').mkdir()
            (root / 'state').mkdir()
            (root / 'config/config.yaml').write_text('sidebar:\n  sort_by: group\n')
            def tmux(*args):
                return subprocess.run(['tmux', '-L', token, *args], check=True, text=True, capture_output=True, timeout=5).stdout.strip()
            def wait(predicate, limit=12):
                end = time.monotonic() + limit
                while time.monotonic() < end:
                    if predicate(): return True
                    time.sleep(.1)
                return False
            master = slave = None
            client = daemon = other = None
            master2 = slave2 = None
            try:
                tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'sleep 60')
                tmux('set-option', '-g', '@tabby_sidebar', 'enabled')
                tmux('new-window', '-d', '-t', 'projects:', 'sleep 60')
                server = tmux('display-message', '-p', '#{socket_path}')
                pid = tmux('display-message', '-p', '#{pid}')
                sid = tmux('display-message', '-p', '-t', 'projects', '#{session_id}')
                prefix = token + '-'
                env = dict(os.environ, TMUX=f'{server},{pid},0', TABBY_RUNTIME_PREFIX=prefix,
                           TABBY_CONFIG_DIR=str(root / 'config'), TABBY_STATE_DIR=str(root / 'state'),
                           SLON_SOCKET=token, SLON_SESSION='projects')
                master, slave = os.openpty()
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 40, 160, 0, 0))
                tty = os.ttyname(slave)
                client_env = dict(env, TERM='xterm-256color')
                client_env.pop('TMUX', None)
                client = subprocess.Popen(['tmux', '-L', token, 'attach', '-t', 'projects'], stdin=slave, stdout=slave, stderr=slave, env=client_env, start_new_session=True)
                env['TABBY_INVOKING_TTY'] = tty
                daemon = subprocess.Popen([str(TABBY), 'daemon', '-session', sid], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                socket_path = Path('/tmp') / (prefix + 'tabby-daemon-' + sid + '.sock')
                self.assertTrue(wait(socket_path.exists), 'daemon did not start')
                def panes():
                    return tmux('list-panes', '-s', '-t', 'projects', '-F', '#{pane_id}|#{pane_start_command}').splitlines()
                self.assertTrue(wait(lambda: any('render sidebar' in p for p in panes())), 'TUI was not created')
                before = {p.split('|')[0] for p in panes() if 'render sidebar' not in p}
                subprocess.run(['/usr/bin/python3', str(HELPER), 'on', tty], env=env, check=True, timeout=20)
                self.assertTrue(wait(lambda: not any('render sidebar' in p for p in panes())))
                self.assertTrue(before.issubset({p.split('|')[0] for p in panes()}))
                tmux('new-window', '-d', '-t', 'projects:', 'sleep 60')
                tmux('set-option', '-t', 'projects', '@slon_device', 'mobile')
                subprocess.run(['/usr/bin/python3', str(HELPER), 'attached', '/dev/pts/999'], env=env, check=True, timeout=20)
                self.assertEqual(tmux('show-option', '-gqv', '@slon_native_sidebar'), '1')
                tmux('set-option', '-t', 'projects', '@slon_device', 'desktop')
                time.sleep(4)
                self.assertFalse(any('render sidebar' in p for p in panes()), 'renderer restarted in native mode')
                daemon.terminate()
                daemon.wait(timeout=5)
                daemon = subprocess.Popen([str(TABBY), 'daemon', '-session', sid], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.assertTrue(wait(socket_path.exists), 'daemon did not restart')
                time.sleep(2)
                self.assertFalse(any('render sidebar' in p for p in panes()), 'renderer restarted after daemon restart')
                for key in ('SLON_SOCKET', 'SLON_SESSION', 'TABBY_RUNTIME_PREFIX'):
                    tmux('set-environment', '-g', key, env[key])
                tmux('set-hook', '-g', 'client-attached[87]',
                     f'run-shell -b "/usr/bin/python3 {HELPER} attached #{{client_tty}}"')
                master2, slave2 = os.openpty()
                fcntl.ioctl(slave2, termios.TIOCSWINSZ, struct.pack('HHHH', 40, 160, 0, 0))
                other = subprocess.Popen(['tmux', '-L', token, 'attach', '-t', 'projects'], stdin=slave2, stdout=slave2, stderr=slave2, env=client_env, start_new_session=True)
                other_tty = os.ttyname(slave2)
                self.assertTrue(wait(lambda: other_tty in tmux('list-clients', '-F', '#{client_tty}')))
                self.assertTrue(wait(lambda: tty not in tmux('list-clients', '-F', '#{client_tty}')))
                self.assertEqual(tmux('show-option', '-qv', '-t', 'projects', '@slon_device'), 'terminal')
                self.assertTrue(wait(lambda: any('render sidebar' in p for p in panes())), 'TUI did not return')
                self.assertTrue(before.issubset({p.split('|')[0] for p in panes()}))
            finally:
                subprocess.run(['tmux', '-L', token, 'kill-server'], capture_output=True)
                for process in (client, other, daemon):
                    if process and process.poll() is None:
                        process.terminate()
                        try: process.wait(timeout=4)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=2)
                for fd in (master, slave, master2, slave2):
                    if fd is not None: os.close(fd)
                for path in Path('/tmp').glob(token + '-tabby-daemon-*'):
                    path.unlink(missing_ok=True)
