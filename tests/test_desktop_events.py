import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
import uuid


class DesktopEventsTest(unittest.TestCase):
    def test_tmux_switch_hook_notifies_listener(self):
        name = 'slon-events-' + uuid.uuid4().hex[:8]
        subprocess.run(['tmux', '-L', name, '-f', '/dev/null', 'new-session', '-d', '-s', 'projects'], check=True)
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', name, 'kill-server'], capture_output=True))
        def tmux(*args):
            return subprocess.check_output(['tmux', '-L', name, *args], text=True).strip()
        session, window, tmux_path = tmux('display-message', '-p', '-t', 'projects',
                                           '#{session_id} #{window_id} #{socket_path}').split()
        with tempfile.TemporaryDirectory() as runtime:
            directory = Path(runtime) / 'slon-desktop-events'
            directory.mkdir()
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
                listener.bind(str(directory / 'test.sock'))
                listener.listen()
                listener.settimeout(2)
                script = Path(__file__).resolve().parents[1] / 'desktop/ack-notification.py'
                subprocess.run([sys.executable, str(script), session, window, tmux_path],
                               env=dict(os.environ, XDG_RUNTIME_DIR=runtime), check=True)
                peer, _ = listener.accept()
                with peer:
                    payload = peer.recv(256).decode().strip()
                self.assertRegex(payload, rf'^\d+ {window}$')
