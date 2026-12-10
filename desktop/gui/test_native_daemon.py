"""Exercise Tabby's existing daemon on a disposable tmux server."""
import json
import fcntl
import os
from pathlib import Path
import secrets
import socket
import subprocess
import struct
import tempfile
import termios
import time
import unittest

import native_model as model

TABBY = Path.home() / '.local/share/agent-terminal/tabby/bin/tabby'


@unittest.skipUnless(TABBY.is_file(), 'installed Tabby is required')
class TabbyIntegrationTest(unittest.TestCase):
    def test_reorder_and_collapse(self):
        token = 'slon-native-test-' + secrets.token_hex(4)
        cache = Path.home() / '.cache/agent-terminal'
        with tempfile.TemporaryDirectory(prefix='native-daemon-', dir=cache) as temporary:
            root = Path(temporary)
            (root / 'config').mkdir()
            (root / 'state').mkdir()
            (root / 'config/config.yaml').write_text(
                'groups:\n  - name: project\n    working_dir: ' + temporary + '\nsidebar:\n  sort_by: group\n')
            daemon = None
            client = None
            master = slave = None
            socket_path = None
            try:
                model.tmux(token, '-f', '/dev/null', 'new-session', '-d', '-s', 'projects',
                           '-c', temporary, 'sleep 20')
                model.tmux(token, 'new-window', '-d', '-t', 'projects:', '-c', temporary, 'sleep 20')
                for wid in ('@0', '@1'):
                    model.tmux(token, 'set-option', '-w', '-t', wid, '@tabby_group', 'project')
                server_socket = model.tmux(token, 'display-message', '-p', '#{socket_path}')
                pid = model.tmux(token, 'display-message', '-p', '#{pid}')
                sid = model.tmux(token, 'display-message', '-p', '-t', 'projects', '#{session_id}')
                prefix = token + '-'
                env = dict(os.environ, TMUX=f'{server_socket},{pid},0', TABBY_RUNTIME_PREFIX=prefix,
                           TABBY_CONFIG_DIR=str(root / 'config'), TABBY_STATE_DIR=str(root / 'state'))
                master, slave = os.openpty()
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 40, 120, 0, 0))
                client_env = dict(env, TERM='xterm-256color')
                client_env.pop('TMUX', None)
                client = subprocess.Popen(['tmux', '-L', token, 'attach-session', '-t', 'projects'],
                                          stdin=slave, stdout=slave, stderr=slave, env=client_env,
                                          start_new_session=True)
                env['TABBY_INVOKING_TTY'] = os.ttyname(slave)
                daemon = subprocess.Popen([str(TABBY), 'daemon', '-session', sid], env=env,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                socket_path = Path('/tmp') / (prefix + 'tabby-daemon-' + sid + '.sock')
                for _ in range(50):
                    if socket_path.exists():
                        break
                    if daemon.poll() is not None:
                        self.fail('Tabby daemon exited during startup')
                    time.sleep(.1)
                self.assertTrue(socket_path.exists())
                # Let the daemon consume the initial window/group snapshot.
                time.sleep(.7)
                message = {'type': 'input', 'target': {'kind': 'sidebar-popup', 'instance': 'native-test'},
                           'payload': {'type': 'action', 'resolved_action': 'reorder_window',
                                       'resolved_target': '@0\x1f@1'}}
                with socket.socket(socket.AF_UNIX) as connection:
                    connection.settimeout(3)
                    connection.connect(str(socket_path))
                    connection.sendall((json.dumps(message) + '\n').encode())
                for _ in range(30):
                    order = model.tmux(token, 'list-windows', '-t', 'projects', '-F', '#{window_id}').splitlines()
                    if order == ['@1', '@0']:
                        break
                    time.sleep(.1)
                self.assertEqual(order, ['@1', '@0'])
                subprocess.run([str(TABBY), 'hook', 'toggle-group-collapse', 'project', 'collapse'],
                               env=env, check=True, capture_output=True, timeout=5)
                for _ in range(30):
                    collapsed = model.tmux(token, 'show-option', '-qv', '-t', 'projects',
                                           '@tabby_grp_collapsed_project')
                    if collapsed == '1':
                        break
                    time.sleep(.1)
                self.assertEqual(collapsed, '1')
                subprocess.run([str(TABBY), 'hook', 'toggle-collapse-sidebar'],
                               env=env, check=True, capture_output=True, timeout=5)
                for _ in range(30):
                    hidden = model.tmux(token, 'show-option', '-gqv', '@agent_sidebar_hidden')
                    if hidden == '1':
                        break
                    time.sleep(.1)
                self.assertEqual(hidden, '1')
                subprocess.run([str(TABBY), 'hook', 'toggle-collapse-sidebar'],
                               env=env, check=True, capture_output=True, timeout=5)
                for _ in range(30):
                    hidden = model.tmux(token, 'show-option', '-gqv', '@agent_sidebar_hidden')
                    if hidden != '1':
                        break
                    time.sleep(.1)
                self.assertNotEqual(hidden, '1')
            finally:
                subprocess.run(['tmux', '-L', token, 'kill-server'], capture_output=True)
                if client and client.poll() is None:
                    client.terminate()
                    try:
                        client.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        client.kill()
                        client.wait(timeout=2)
                if master is not None:
                    os.close(master)
                if slave is not None:
                    os.close(slave)
                if daemon and daemon.poll() is None:
                    daemon.terminate()
                    daemon.wait(timeout=5)
                # These names are unique to this isolated test daemon.
                for path in Path('/tmp').glob(token + '-tabby-daemon-*'):
                    path.unlink(missing_ok=True)


if __name__ == '__main__':
    unittest.main()
