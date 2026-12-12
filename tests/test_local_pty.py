import base64
import json
import os
from pathlib import Path
import selectors
import subprocess
import time
import unittest
import uuid

class LocalPtyTest(unittest.TestCase):
    def test_input_resize_and_jobs_survive_ui_exit(self):
        socket = 'slon-local-test-' + uuid.uuid4().hex[:8]
        env = dict(os.environ, SLON_SOCKET=socket, SLON_SESSION='projects')
        subprocess.run(['tmux', '-L', socket, '-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'bash --noprofile --norc'], check=True)
        subprocess.run(['tmux', '-L', socket, 'set-option', '-t', 'projects', 'status', 'off'], check=True)
        process = subprocess.Popen(['python3', str(Path(__file__).parents[1] / 'server/local_pty.py'), 'local-test-token-123456', '80', '24'],
                                   env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            selector = selectors.DefaultSelector()
            selector.register(process.stdout, selectors.EVENT_READ)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                state = subprocess.run(['tmux', '-L', socket, 'show-options', '-qv', '-t', 'projects', '@slon_device'],capture_output=True,text=True)
                if state.stdout.strip() == 'desktop': break
                time.sleep(.05)
            self.assertEqual(state.stdout.strip(), 'desktop')
            process.stdin.write((json.dumps({'resize': [100, 30]})+'\n').encode())
            process.stdin.write((json.dumps({'input': base64.b64encode(b"printf 'SLON_LOCAL_OK'; stty size\r").decode()})+'\n').encode())
            process.stdin.flush()
            data = b''
            pending = b''
            while time.monotonic() < deadline:
                if not selector.select(.2): continue
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk: break
                pending += chunk
                while b'\n' in pending:
                    line, pending = pending.split(b'\n',1)
                    data += base64.b64decode(json.loads(line)['output'])
                if b'30 100' in data: break
            self.assertIn(b'SLON_LOCAL_OK', data)
            self.assertIn(b'30 100', data)
            process.stdin.close()
            process.wait(timeout=10)
            self.assertEqual(subprocess.run(['tmux', '-L', socket, 'has-session', '-t', 'projects']).returncode, 0)
        finally:
            if process.poll() is None: process.kill()
            process.wait()
            process.stdin.close()
            selector.close()
            process.stdout.close()
            process.stderr.close()
            subprocess.run(['tmux', '-L', socket, 'kill-server'], capture_output=True)
