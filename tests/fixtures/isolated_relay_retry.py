#!/usr/bin/env python3
"""Retry a queued relay removal against a disposable, real SSH server."""
import os
from pathlib import Path
import pwd
import socket
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'server'))
from activity_observer import CleanupScheduler
from relay_cleanup import PendingRelayRemovals
from relay_config import DEFAULT


def wait_for(predicate, description, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.1)
    raise RuntimeError('Timed out: ' + description)


def main():
    cache = Path.home() / '.cache/slon/relay-tests'
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='slon-relay-retry-', dir=cache) as directory:
        root = Path(directory)
        os.environ['HOME'] = str(root)
        for key in ('host', 'admin', 'phone1', 'phone2'):
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(root / key)], check=True)
        admin_keys = root / 'admin_keys'
        admin_keys.write_text((root / 'admin.pub').read_text())
        relay_keys = root / 'relay_keys'
        first_id, second_id = '1' * 32, '2' * 32
        def line(key, device_id):
            public = ' '.join((root / (key + '.pub')).read_text().split()[:2])
            return f'restrict,port-forwarding,permitopen="127.0.0.1:22058" {public} slon-device-{device_id}\n'
        untouched = line('phone2', second_id)
        relay_keys.write_text(line('phone1', first_id) + untouched)
        # A forced command represents the remote privileged helper. Only its
        # fixed key-file path is redirected; the authorization code is unchanged.
        helper = root / 'relay_helper.py'
        source = (REPO / 'server/relay_authorize.py').read_text()
        source = source.replace("Path('/home/slon-relay/.ssh/authorized_keys')", f'Path({str(relay_keys)!r})')
        helper.write_text(source)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        known = root / 'known_hosts'
        host_key = ' '.join((root / 'host.pub').read_text().split()[:2])
        known.write_text(f'[127.0.0.1]:{port} {host_key}\n')
        config = {**DEFAULT, 'target': pwd.getpwuid(os.getuid()).pw_name + '@127.0.0.1',
                  'port': port, 'identity': str(root / 'admin'), 'jump': '', 'knownHosts': str(known)}
        pending = PendingRelayRemovals(root / '.local/state/slon/relay-removals.json')
        pending.add(first_id, config, purpose='remove')
        scheduler = CleanupScheduler(home=root, interval=60)
        scheduler.tick(0)
        wait_for(lambda: scheduler.process is not None and scheduler.process.poll() is not None, 'offline cleanup')
        if len(pending.list()) != 1 or relay_keys.read_text() != line('phone1', first_id) + untouched:
            raise RuntimeError('Offline attempt altered the queue or keys')
        sshd_config = root / 'sshd_config'
        sshd_config.write_text(f'Port {port}\nListenAddress 127.0.0.1\nHostKey {root / "host"}\n'
            f'PidFile {root / "sshd.pid"}\nAuthorizedKeysFile {admin_keys}\nStrictModes no\nUsePAM no\n'
            f'PasswordAuthentication no\nForceCommand /usr/bin/python3 {helper}\n')
        with (root / 'sshd.log').open('w') as log:
            daemon = subprocess.Popen(['/usr/bin/sshd', '-D', '-e', '-f', str(sshd_config)], stdout=log, stderr=log)
            try:
                def listening():
                    if daemon.poll() is not None:
                        raise RuntimeError('sshd stopped: ' + (root / 'sshd.log').read_text())
                    with socket.socket() as sock:
                        return sock.connect_ex(('127.0.0.1', port)) == 0
                wait_for(listening, 'relay sshd')
                # A changed host key must leave the pending operation intact.
                bad_key = ' '.join((root / 'phone1.pub').read_text().split()[:2])
                known.write_text(f'[127.0.0.1]:{port} {bad_key}\n')
                scheduler.tick(60)
                wait_for(lambda: scheduler.process is not None and scheduler.process.poll() is not None, 'untrusted relay')
                if len(pending.list()) != 1 or relay_keys.read_text() != line('phone1', first_id) + untouched:
                    raise RuntimeError('Untrusted relay changed the queue or keys')
                known.write_text(f'[127.0.0.1]:{port} {host_key}\n')
                scheduler.tick(120)
                wait_for(lambda: scheduler.process is not None and scheduler.process.poll() is not None, 'online cleanup')
                if pending.list() or relay_keys.read_text() != untouched:
                    raise RuntimeError('Retry did not remove only the requested key')
                print('Offline and untrusted relay cleanup was retried; only the revoked key was removed.')
            finally:
                daemon.terminate()
                daemon.wait(timeout=5)


if __name__ == '__main__':
    main()
