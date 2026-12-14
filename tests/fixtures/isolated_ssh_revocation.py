#!/usr/bin/env python3
"""Exercise live SSH revocation without changing the host's SSH service."""
import os
from pathlib import Path
import pwd
import select
import socket
import subprocess
import tempfile
import time
import uuid

REPO = Path(__file__).resolve().parents[2]


def wait_for(predicate, description, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.1)
    raise RuntimeError('Timed out: ' + description)


def main():
    cache = Path.home() / '.cache/slon/ssh-tests'
    cache.mkdir(parents=True, exist_ok=True)
    name = 'slon-revoke-' + uuid.uuid4().hex[:12]
    with tempfile.TemporaryDirectory(prefix=name, dir=cache) as directory:
        root = Path(directory)
        for key in ('host', 'phone1', 'phone2'):
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '',
                            '-f', str(root / key)], check=True)
        keys = root / 'authorized_keys'
        first = (root / 'phone1.pub').read_text()
        second = (root / 'phone2.pub').read_text()
        keys.write_text(first + second)
        # Production uses a fixed system path; redirect only that dependency in
        # this isolated test, while retaining the actual SLON server and sshd.
        wrapper = root / 'server.py'
        wrapper.write_text('import functools, runpy, sys\nfrom pathlib import Path\n'
            f'sys.path.insert(0, {str(REPO / "server")!r})\n'
            'import session_auth\n'
            f'session_auth.authorized = functools.partial(session_auth.authorized, key_file=Path({str(keys)!r}))\n'
            f'runpy.run_path({str(REPO / "server/slon.py")!r}, run_name="__main__")\n')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        config = root / 'sshd_config'
        config.write_text(f'Port {port}\nListenAddress 127.0.0.1\nHostKey {root / "host"}\n'
            f'PidFile {root / "sshd.pid"}\nAuthorizedKeysFile {keys}\nStrictModes no\nUsePAM no\n'
            f'PasswordAuthentication no\nExposeAuthInfo yes\nForceCommand /usr/bin/python3 {wrapper}\n'
            f'SetEnv HOME={root} SLON_SOCKET={name} SLON_SESSION=test SLON_TMUX_CONFIG=/dev/null '
            f'TABBY_STATE_DIR={root / "state"} TABBY_RUNTIME_PREFIX={name}-\n')
        log = (root / 'sshd.log').open('w')
        daemon = subprocess.Popen(['/usr/bin/sshd', '-D', '-e', '-f', str(config)], stdout=log, stderr=log)
        clients = []
        def ssh(key, *args):
            return ['ssh', '-F', '/dev/null', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
                    '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
                    '-o', 'LogLevel=ERROR', '-i', str(root / key), '-p', str(port),
                    *args, pwd.getpwuid(os.getuid()).pw_name + '@127.0.0.1']
        def tmux(*args):
            return subprocess.run(['tmux', '-L', name, *args], text=True, capture_output=True)
        try:
            def listening():
                if daemon.poll() is not None:
                    raise RuntimeError('sshd stopped: ' + (root / 'sshd.log').read_text())
                with socket.socket() as sock:
                    return sock.connect_ex(('127.0.0.1', port)) == 0
            wait_for(listening, 'sshd')
            for key in ('phone1', 'phone2'):
                client = subprocess.Popen(ssh(key) + ['watch'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                clients.append(client)
                ready, _, _ = select.select([client.stdout], [], [], 20)
                line = client.stdout.readline() if ready else b''
                if not line.startswith(b'{'):
                    if client.poll() is None and ready:
                        client.wait(timeout=5)
                    error = client.stderr.read().decode(errors='replace') if client.poll() is not None else ''
                    raise RuntimeError(key + ' did not start its watch channel: ' + repr(line) + ' ' + error)
            tmux('send-keys', '-t', 'test', 'printf "SLON_REVOCATION_SURVIVED\\n"', 'Enter')
            wait_for(lambda: 'SLON_REVOCATION_SURVIVED' in tmux('capture-pane', '-p', '-t', 'test').stdout,
                     'terminal content')
            terminal = subprocess.Popen(ssh('phone1', '-tt') + ['terminal', 'phone1-test-token-123456'],
                                        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            clients.append(terminal)
            wait_for(lambda: tmux('show-option', '-t', 'test', '-qv', '@slon_owner').stdout.strip()
                     == 'phone1-test-token-123456', 'first phone terminal')
            keys.write_text(second)
            wait_for(lambda: clients[0].poll() is not None and terminal.poll() is not None,
                     'revoked watch and terminal to exit')
            if clients[1].poll() is not None:
                raise RuntimeError('Second phone was disconnected')
            if tmux('has-session', '-t', '=test').returncode:
                raise RuntimeError('tmux session was lost')
            if 'SLON_REVOCATION_SURVIVED' not in tmux('capture-pane', '-p', '-t', 'test').stdout:
                raise RuntimeError('Terminal content was lost')
            denied = subprocess.run(ssh('phone1') + ['watch'], stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=10)
            if denied.returncode == 0:
                raise RuntimeError('Revoked phone can reconnect')
            survivor = subprocess.Popen(ssh('phone2') + ['watch'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            clients.append(survivor)
            ready, _, _ = select.select([survivor.stdout], [], [], 15)
            if not ready or not survivor.stdout.readline().startswith(b'{'):
                raise RuntimeError('Second phone cannot reconnect')
            print('Live SSH revocation: revoked terminal and watch disconnected; second device and tmux survived.')
        finally:
            for client in clients:
                if client.poll() is None:
                    client.terminate()
                try:
                    client.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    client.kill()
                    client.wait()
            daemon.terminate()
            daemon.wait(timeout=5)
            tmux('kill-server')
            # Shells may write history while exiting after the tmux server stops.
            time.sleep(1)
            log.close()


if __name__ == '__main__':
    main()
