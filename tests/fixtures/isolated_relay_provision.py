"""Provision and exercise a relay in disposable user, mount and network namespaces."""
import json
import os
from pathlib import Path
import pwd
import shutil
import socket
import subprocess
import tempfile
import time

outer = os.environ.get('SLON_TEST_OUTER_NAMESPACES', '').split('|')
current = [os.readlink('/proc/self/ns/' + name) for name in ('user', 'mnt', 'net')]
if os.geteuid() != 0 or len(outer) != 3 or any(a == b for a, b in zip(outer, current)):
    raise SystemExit('This fixture requires isolated user, mount and network namespaces')

repo = Path(__file__).resolve().parents[2]
subprocess.run(['/usr/bin/ip', 'link', 'set', 'lo', 'up'], check=True)
with tempfile.TemporaryDirectory(prefix='slon-relay-provision-') as directory:
    root = Path(directory)
    provision_script = root / 'relay_provision_remote.py'
    provision_script.write_bytes((repo / 'server/relay_provision_remote.py').read_bytes())
    authorization_script = root / 'relay_authorize.py'
    authorization_script.write_bytes((repo / 'server/relay_authorize.py').read_bytes())
    def bind(source, destination):
        subprocess.run(['/usr/bin/mount', '--bind', str(source), str(destination)], check=True)

    etc = root / 'etc'
    etc.mkdir()
    for name in ('nsswitch.conf', 'login.defs', 'shells', 'ld.so.cache'):
        source = Path('/etc') / name
        if source.is_file():
            shutil.copyfile(source, etc / name)
    for name, content in {
        'passwd': 'root:x:0:0:root:/root:/bin/bash\n',
        'group': 'root:x:0:\n',
        'shadow': 'root:!:19000:0:99999:7:::\n',
        'gshadow': 'root:!::\n', 'subuid': '', 'subgid': '',
    }.items():
        source = etc / name
        source.write_text(content)
        source.chmod(0o600 if name in ('shadow', 'gshadow') else 0o644)
    (etc / 'ssh').mkdir()
    bind(etc, '/etc')
    for name, target in (('home', '/home'), ('locks', '/run/lock'), ('empty', '/usr/share/empty.sshd')):
        source = root / name
        source.mkdir(mode=0o755)
        bind(source, target)
    host_key = Path('/etc/ssh/test_host_key')
    subprocess.run(['/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(host_key)], check=True)
    config = Path('/etc/ssh/sshd_config')
    config.write_text('Port 22442\nListenAddress 127.0.0.1\nHostKey /etc/ssh/test_host_key\n'
                      'PidFile /run/lock/slon-test-sshd.pid\nUsePAM no\n')
    fakebin = root / 'bin'
    fakebin.mkdir()
    systemctl = fakebin / 'systemctl'
    systemctl.write_text('#!/bin/sh\nexit 0\n')
    systemctl.chmod(0o755)
    env = {**os.environ, 'PATH': str(fakebin) + ':/usr/bin:/bin'}
    command = ['/usr/bin/python3', '-c',
               'import runpy,sys,subprocess\n'
               'try: runpy.run_path(sys.argv[1])["main"]()\n'
               'except subprocess.CalledProcessError as e:\n'
               ' print(e.stderr, file=sys.stderr); sys.exit(1)\n', str(provision_script)]
    def provision(port):
        result = subprocess.run(command, input=json.dumps({'port': port, 'adminUser': 'root'}) + '\n',
                                text=True, capture_output=True, timeout=30, env=env)
        if result.returncode:
            raise RuntimeError('relay provisioning failed: ' + result.stderr)
        if json.loads(result.stdout).get('ok') is not True:
            raise RuntimeError('relay provisioning was not acknowledged')

    provision(22058)
    account = pwd.getpwnam('slon-relay')
    assert account.pw_dir == '/home/slon-relay' and account.pw_shell.endswith('/nologin')
    key = root / 'phone'
    subprocess.run(['/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True)
    second_key = root / 'second-phone'
    subprocess.run(['/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(second_key)], check=True)
    authorized = Path('/home/slon-relay/.ssh/authorized_keys')
    def authorize(operation, device, private_key=None):
        request = {'action': operation, 'id': device, 'port': 22058}
        if private_key is not None:
            request['key'] = ' '.join(private_key.with_suffix('.pub').read_text().split()[:2])
        result = subprocess.run(['/usr/bin/python3', str(authorization_script)],
                                input=json.dumps(request) + '\n', text=True, capture_output=True, timeout=10)
        if result.returncode or json.loads(result.stdout).get('ok') is not True:
            raise RuntimeError('relay key update failed: ' + result.stderr)
    authorize('add', 'a' * 32, key)
    authorize('add', 'b' * 32, second_key)
    phone_keys = authorized.read_text()
    before = config.read_text()
    provision(22058)
    assert config.read_text() == before
    provision(22059)
    assert 'PermitOpen 127.0.0.1:22058 127.0.0.1:22059' in config.read_text()
    assert authorized.read_text() == phone_keys
    sshd = subprocess.Popen(['/usr/bin/sshd', '-D', '-e', '-f', str(config)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for _ in range(100):
            if sshd.poll() is not None:
                raise RuntimeError('isolated sshd stopped: ' + sshd.stderr.read().decode())
            try:
                with socket.create_connection(('127.0.0.1', 22442), timeout=.2):
                    break
            except OSError:
                time.sleep(.05)
        else:
            raise RuntimeError('isolated sshd did not start')
        listener = socket.create_server(('127.0.0.1', 22058))
        listener.settimeout(8)
        args = ['/usr/bin/ssh', '-i', str(key), '-p', '22442', '-o', 'IdentitiesOnly=yes',
                '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
                '-o', 'BatchMode=yes', '-W']
        allowed = subprocess.Popen([*args, '127.0.0.1:22058', 'slon-relay@127.0.0.1'],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            connection, _ = listener.accept()
            connection.close()
        finally:
            allowed.terminate()
            allowed.communicate(timeout=5)
            listener.close()
        denied = subprocess.run([*args, '127.0.0.1:22060', 'slon-relay@127.0.0.1'],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        if denied.returncode == 0 or b'administratively prohibited' not in denied.stderr:
            raise RuntimeError('Unapproved relay target was not rejected')
        denied_key = subprocess.run([*args, '127.0.0.1:22059', 'slon-relay@127.0.0.1'],
                                    stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        if denied_key.returncode == 0 or b'administratively prohibited' not in denied_key.stderr:
            raise RuntimeError('A phone key accessed another allowed relay port')
        listener = socket.create_server(('127.0.0.1', 22058))
        listener.settimeout(8)
        args_second = args.copy()
        args_second[args_second.index(str(key))] = str(second_key)
        second = subprocess.Popen([*args_second, '127.0.0.1:22058', 'slon-relay@127.0.0.1'],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            active_connection, _ = listener.accept()
            authorize('remove', 'a' * 32)
            rejected = subprocess.run([*args, '127.0.0.1:22058', 'slon-relay@127.0.0.1'],
                                      stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
            if rejected.returncode == 0 or b'Permission denied' not in rejected.stderr:
                raise RuntimeError('Revoked phone key was still accepted')
            if second.poll() is not None:
                raise RuntimeError('Revoking one phone disconnected another phone')
            active_connection.settimeout(5)
            marker = b'SLON_RELAY_STILL_ACTIVE'
            second.stdin.write(marker)
            second.stdin.flush()
            received = b''
            while len(received) < len(marker):
                chunk = active_connection.recv(len(marker) - len(received))
                if not chunk:
                    break
                received += chunk
            if received != marker:
                raise RuntimeError('Other phone could no longer send data after revocation')
            retry = subprocess.Popen([*args_second, '127.0.0.1:22058', 'slon-relay@127.0.0.1'],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                retry_connection, _ = listener.accept()
                retry_connection.close()
            finally:
                retry.terminate()
                retry.communicate(timeout=5)
            active_connection.close()
        finally:
            second.terminate()
            second.communicate(timeout=5)
            listener.close()
        print('Isolated relay provisioning, repeated setup and restricted SSH forwarding passed.')
    finally:
        sshd.terminate()
        sshd.communicate(timeout=5)
