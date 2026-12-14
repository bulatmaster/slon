"""Validate fresh endpoint setup with real sshd and nft in private namespaces."""
import os
import base64
import atexit
from pathlib import Path
import socket
import select
import shutil
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'network'))
import install
import device_admin


def runner(args, **kwargs):
    if args[0] == '/usr/bin/systemctl':
        code = 3 if 'is-active' in args and not kwargs.get('check') else 0
        output = b'not-found\n' if 'show' in args else b''
        return subprocess.CompletedProcess(args, code, stdout=output, stderr=b'')
    return subprocess.run(args, **kwargs)


subprocess.run(['/usr/bin/ip', 'link', 'set', 'lo', 'up'], check=True)
peer = subprocess.Popen(['/usr/bin/unshare', '--net', '/usr/bin/sleep', '120'])
atexit.register(lambda: peer.terminate() if peer.poll() is None else None)
subprocess.run(['/usr/bin/ip', 'link', 'add', 'slon-test0', 'type', 'veth', 'peer', 'name', 'slon-peer0'], check=True)
subprocess.run(['/usr/bin/ip', 'link', 'set', 'slon-peer0', 'netns', str(peer.pid)], check=True)
subprocess.run(['/usr/bin/ip', 'address', 'add', '192.0.2.1/24', 'dev', 'slon-test0'], check=True)
subprocess.run(['/usr/bin/ip', 'link', 'set', 'slon-test0', 'up'], check=True)
for args in (['link', 'set', 'lo', 'up'], ['link', 'set', 'slon-peer0', 'up'],
             ['address', 'add', '192.0.2.3/24', 'dev', 'slon-peer0'],
             ['address', 'add', '192.0.2.5/32', 'dev', 'slon-peer0']):
    subprocess.run(['/usr/bin/nsenter', '-t', str(peer.pid), '-n', '/usr/bin/ip', *args], check=True)
with tempfile.TemporaryDirectory(prefix='slon-fresh-endpoint-') as directory:
    root = Path(directory)
    (root / 'etc/ssh').mkdir(parents=True)
    (root / 'etc/systemd/system').mkdir(parents=True)
    empty = root / 'empty'
    empty.mkdir(mode=0o755)
    subprocess.run(['/usr/bin/mount', '--bind', str(empty), '/usr/share/empty.sshd'], check=True)
    key = root / 'host'
    subprocess.run(['/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True)
    user = os.environ.get('USER', 'root')
    install.bootstrap_fresh_endpoint(user, root / 'home', root / 'repo', system_root=root,
        runner=runner, key_loader=lambda *_: key.read_bytes(), owner_uid=os.getuid())
    sshd = root / 'etc/ssh/sshd_config_slon'
    firewall = root / 'etc/ssh/slon-lan.nft'
    if '192.168.0.' in sshd.read_text() or '192.168.0.' in firewall.read_text():
        raise RuntimeError('Fresh endpoint contains a legacy address')
    subprocess.run(['/usr/bin/nft', '-f', str(firewall)], check=True)
    result = subprocess.run(['/usr/bin/nft', 'list', 'table', 'inet', 'slon_lan'],
                            capture_output=True, text=True, check=True)
    if '127.0.0.1' not in result.stdout:
        raise RuntimeError('Loopback-only rule was not applied')
    # Present the fresh test files at their fixed system paths only inside this
    # private mount namespace, so the real helper validates the staged host key.
    subprocess.run(['/usr/bin/mount', '--bind', str(root / 'etc/ssh'), '/etc/ssh'], check=True)
    authorized = root / 'etc/ssh/slon_phone_authorized_keys'
    raw = b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + bytes([17]) * 32
    public_key = 'ssh-ed25519 ' + base64.b64encode(raw).decode()
    reloads = []
    def helper_runner(args, input_text=None):
        if args[0] == '/usr/bin/systemctl':
            reloads.append(args)
            return subprocess.CompletedProcess(args, 0, stdout='')
        return device_admin.run_command(args, input_text)
    manager = device_admin.EndpointManager(sshd, firewall, authorized, helper_runner)
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(('0.0.0.0', 2222))
    listener.listen()
    def connect_from(address):
        program = ('import socket,sys; s=socket.socket(); s.settimeout(.5); '
                   's.bind((sys.argv[1],0)); s.connect(("192.0.2.1",2222))')
        return subprocess.run(['/usr/bin/nsenter', '-t', str(peer.pid), '-n', '/usr/bin/python3',
                               '-c', program, address], capture_output=True).returncode == 0
    if connect_from('192.0.2.3'):
        raise RuntimeError('Fresh endpoint unexpectedly accepts an unapproved address')
    manager.register(user, 'a' * 32, public_key, '192.0.2.3')
    if not connect_from('192.0.2.3') or connect_from('192.0.2.5'):
        raise RuntimeError('Firewall did not restrict the first approved address')
    manager.revoke('a' * 32)
    if authorized.read_text():
        raise RuntimeError('Cancelled provisional key remained authorized')
    if connect_from('192.0.2.3'):
        raise RuntimeError('Cancelled phone address remained allowed')
    manager.register(user, 'b' * 32, public_key, '192.0.2.3')
    manager.commit('b' * 32)
    if 'slon-device-' + 'b' * 32 not in authorized.read_text():
        raise RuntimeError('First device authorization was not committed')
    second_raw = b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + bytes([18]) * 32
    second_key = 'ssh-ed25519 ' + base64.b64encode(second_raw).decode()
    manager.register(user, 'd' * 32, second_key, '192.0.2.5')
    if not connect_from('192.0.2.5'):
        raise RuntimeError('Temporary second phone address was not allowed')
    restarted = device_admin.EndpointManager(sshd, firewall, authorized, helper_runner)
    previous_reloads = len(reloads)
    original_manager, original_lock, original_argv = device_admin.EndpointManager, device_admin.LOCK, sys.argv
    try:
        device_admin.EndpointManager = lambda: restarted
        device_admin.LOCK = root / 'offline-recovery.lock'
        sys.argv = ['device_admin.py', '--recover-offline']
        device_admin.main()
    finally:
        device_admin.EndpointManager, device_admin.LOCK, sys.argv = original_manager, original_lock, original_argv
    if restarted.journal.exists():
        raise RuntimeError('Interrupted registration was not recovered')
    if len(reloads) != previous_reloads:
        raise RuntimeError('Offline recovery attempted to reload an inactive service')
    if connect_from('192.0.2.5') or not connect_from('192.0.2.3'):
        raise RuntimeError('Recovery did not preserve the first phone network access')
    if 'slon-pending-' + 'd' * 32 in authorized.read_text() or 'slon-device-' + 'b' * 32 not in authorized.read_text():
        raise RuntimeError('Recovery altered the wrong device key')
    listener.close()
    if os.environ.get('SLON_BOOTSTRAP_TEST_SSH') == '1':
        phone = root / 'phone'
        subprocess.run(['/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(phone)], check=True)
        manager.register(user, 'c' * 32, ' '.join(phone.with_suffix('.pub').read_text().split()[:2]), '192.0.2.3')
        manager.commit('c' * 32)
        root.chmod(0o755)
        runtime = root / 'runtime'
        shutil.copytree(REPO / 'server', runtime / 'server', ignore=shutil.ignore_patterns('__pycache__'))
        home = root / 'home'
        home.mkdir()
        os.chown(home, 1000, 1000)
        home.chmod(0o700)
        shadow = root / 'shadow'
        shadow.write_text(f'{user}:$6$synthetic$synthetic:19000:0:99999:7:::\n')
        shadow.chmod(0o600)
        subprocess.run(['/usr/bin/mount', '--bind', str(shadow), '/etc/shadow'], check=True)
        socket_name = 'slon-fresh-test-' + str(os.getpid())
        # Host /etc is owned by an unmapped UID in this user namespace.
        text = sshd.read_text().replace('UsePAM yes', 'UsePAM no\nStrictModes no')
        text = text.replace('PidFile /run/sshd-slon.pid', f'PidFile {root}/sshd.pid')
        text = '\n'.join(line for line in text.splitlines() if not line.startswith('ForceCommand '))
        text += (f'\nForceCommand /usr/bin/python3 {runtime}/server/slon.py\n'
                 f'SetEnv HOME={home} TMPDIR={home} TMUX_TMPDIR={home} SLON_SOCKET={socket_name} SLON_SESSION=test '
                 f'SLON_TMUX_CONFIG=/dev/null TABBY_STATE_DIR={home}/state TABBY_RUNTIME_PREFIX=test-\n')
        sshd.write_text(text)
        known = root / 'known_hosts'
        known.write_text('[192.0.2.1]:2222 ' + ' '.join(key.with_suffix('.pub').read_text().split()[:2]) + '\n')
        log = (root / 'sshd.log').open('w')
        daemon = subprocess.Popen(['/usr/bin/sshd', '-D', '-e', '-f', str(sshd)], stdout=log, stderr=log)
        client = None
        try:
            import time
            time.sleep(.5)
            client_args = ['/usr/bin/nsenter', '-t', str(peer.pid), '-n', '/usr/bin/ssh',
                '-F', '/dev/null', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                '-o', 'UserKnownHostsFile=' + str(known), '-o', 'GlobalKnownHostsFile=/dev/null',
                '-o', 'ConnectTimeout=5', '-b', '192.0.2.3', '-p', '2222', '-i', str(phone),
                user + '@192.0.2.1', 'watch']
            client = subprocess.Popen(client_args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            ready, _, _ = select.select([client.stdout], [], [], 15)
            if not ready or not client.stdout.readline().startswith(b'{'):
                client.terminate()
                _, error = client.communicate(timeout=5)
                raise RuntimeError('Fresh endpoint SSH failed: ' + error.decode(errors='replace') +
                                   '\n' + (root / 'sshd.log').read_text())
            manager.revoke('c' * 32)
            client.wait(timeout=10)
            rejected = subprocess.run(client_args, capture_output=True, timeout=10)
            if rejected.returncode == 0 or b'Permission denied' not in rejected.stderr:
                raise RuntimeError('Revoked phone key was not rejected by sshd')
            subprocess.run(['/usr/bin/runuser', '-u', user, '--', '/usr/bin/env', 'TMUX_TMPDIR=' + str(home),
                            '/usr/bin/tmux', '-L', socket_name, 'has-session', '-t', '=test'],
                           capture_output=True, check=True, timeout=5)
            print('Fresh endpoint: real phone-key SSH authentication and live revocation passed.')
        finally:
            if client is not None and client.poll() is None:
                client.terminate()
                client.wait(timeout=5)
            daemon.terminate()
            daemon.wait(timeout=5)
            log.close()
            subprocess.run(['/usr/bin/runuser', '-u', user, '--', '/usr/bin/env', 'TMPDIR=' + str(home), 'TMUX_TMPDIR=' + str(home),
                            '/usr/bin/tmux', '-L', socket_name, 'kill-server'], capture_output=True)
peer.terminate()
peer.wait(timeout=5)
print('Fresh endpoint and first phone authorization validated with real sshd and nft in isolated namespaces.')
