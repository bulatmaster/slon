import base64
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import os
import pwd
import socket
import time
import unittest


def key(n):
    return 'ssh-ed25519 ' + base64.b64encode(b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + bytes([n])*32).decode()


class RelayAuthorizationTest(unittest.TestCase):
    def test_remote_script_preserves_other_keys_and_restricts_forwarding(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'authorized_keys'
            original = key(1) + ' existing\n'
            path.write_text(original)
            script = (Path(__file__).resolve().parents[1] / 'server/relay_authorize.py').read_text()
            script = script.replace("'/home/slon-relay/.ssh/authorized_keys'", repr(str(path)))
            def run(request):
                return subprocess.run([sys.executable, '-c', script], input=json.dumps(request), text=True, capture_output=True)
            device = 'a' * 32
            self.assertEqual(run({'action': 'add', 'id': device, 'key': key(2)}).returncode, 0)
            self.assertEqual(run({'action': 'add', 'id': device, 'key': key(2), 'port': 22059}).returncode, 0)
            self.assertIn('permitopen="127.0.0.1:22058",permitopen="127.0.0.1:22059"', path.read_text())
            self.assertEqual(run({'action': 'remove-port', 'id': device, 'port': 22059}).returncode, 0)
            self.assertIn('permitopen="127.0.0.1:22058"', path.read_text())
            self.assertNotIn('22059', path.read_text())
            content = path.read_text()
            self.assertTrue(content.startswith(original))
            self.assertIn('restrict,port-forwarding,permitopen="127.0.0.1:22058" ' + key(2), content)
            self.assertEqual(run({'action': 'add', 'id': device, 'key': key(2)}).returncode, 0)
            self.assertNotEqual(run({'action': 'add', 'id': 'b'*32, 'key': key(1)}).returncode, 0)
            self.assertEqual(run({'action': 'remove', 'id': device}).returncode, 0)
            self.assertEqual(path.read_text(), original)

    def test_real_sshd_keeps_old_port_when_adding_and_removing_another(self):
        with tempfile.TemporaryDirectory(prefix='slon-relay-sshd-') as directory:
            root = Path(directory)
            host_key, phone_key = root / 'host', root / 'phone'
            for path in (host_key, phone_key):
                subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(path)], check=True)
            public = ' '.join(phone_key.with_suffix('.pub').read_text().split()[:2])
            authorized = root / 'authorized_keys'
            authorized.touch(mode=0o600)
            helper = (Path(__file__).resolve().parents[1] / 'server/relay_authorize.py').read_text()
            helper = helper.replace("'/home/slon-relay/.ssh/authorized_keys'", repr(str(authorized)))
            targets = []
            for _ in range(2):
                target = socket.socket()
                target.bind(('127.0.0.1', 0))
                target.listen()
                target.settimeout(3)
                targets.append(target)
                self.addCleanup(target.close)
            ports = [target.getsockname()[1] for target in targets]
            for port in ports:
                result = subprocess.run([sys.executable, '-c', helper], input=json.dumps(
                    {'action': 'add', 'id': 'a' * 32, 'key': public, 'port': port}), text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr)
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                ssh_port = sock.getsockname()[1]
            config = root / 'sshd_config'
            config.write_text(f'Port {ssh_port}\nListenAddress 127.0.0.1\nHostKey {host_key}\n'
                f'PidFile {root}/pid\nAuthorizedKeysFile {authorized}\nStrictModes no\nUsePAM no\n'
                f'PasswordAuthentication no\nAllowTcpForwarding local\nPermitOpen '
                + ' '.join(f'127.0.0.1:{port}' for port in ports) + '\n')
            sshd = subprocess.Popen(['/usr/bin/sshd', '-D', '-e', '-f', str(config)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            def terminate(process):
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=3)
                if process.stderr:
                    process.stderr.close()
            self.addCleanup(terminate, sshd)
            def connect(target_port):
                with socket.socket() as sock:
                    sock.bind(('127.0.0.1', 0))
                    local = sock.getsockname()[1]
                client = subprocess.Popen(['ssh', '-F', '/dev/null', '-i', str(phone_key), '-p', str(ssh_port),
                    '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
                    '-o', 'GlobalKnownHostsFile=/dev/null', '-o', 'ExitOnForwardFailure=yes', '-N',
                    '-L', f'127.0.0.1:{local}:127.0.0.1:{target_port}',
                    pwd.getpwuid(os.getuid()).pw_name + '@127.0.0.1'],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.addCleanup(terminate, client)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if client.poll() is not None:
                        self.fail('SSH client could not connect to isolated sshd')
                    try:
                        connection = socket.create_connection(('127.0.0.1', local), timeout=.2)
                        connection.settimeout(3)
                        return connection
                    except OSError:
                        time.sleep(.05)
                self.fail('SSH forwarding did not become ready')
            time.sleep(.2)
            for index in (0, 1):
                with connect(ports[index]) as client, targets[index].accept()[0] as server:
                    client.sendall(b'test')
                    self.assertEqual(server.recv(4), b'test')
            result = subprocess.run([sys.executable, '-c', helper], input=json.dumps(
                {'action': 'remove-port', 'id': 'a' * 32, 'port': ports[1]}), text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            with connect(ports[0]) as client, targets[0].accept()[0] as server:
                client.sendall(b'old')
                self.assertEqual(server.recv(3), b'old')
            with connect(ports[1]) as client:
                self.assertEqual(client.recv(1), b'')
            terminate(sshd)


if __name__ == '__main__':
    unittest.main()
