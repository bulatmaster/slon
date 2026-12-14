"""Exercise the endpoint helper inside a disposable Linux network namespace."""
import base64
import json
import os
from pathlib import Path
import pwd
import socket
import selectors
import signal
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'network'))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'server'))
import device_admin
from address_policy import AddressPolicy
from address_service import InterfaceListeners, make_server


def key(value):
    raw = b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + bytes([value]) * 32
    return 'ssh-ed25519 ' + base64.b64encode(raw).decode()


subprocess.run(['/usr/bin/ip', 'link', 'set', 'lo', 'up'], check=True)
subprocess.run(['/usr/bin/ip', 'link', 'add', 'slon-test0', 'type', 'dummy'], check=True)
subprocess.run(['/usr/bin/ip', 'address', 'add', '192.0.2.1/24', 'dev', 'slon-test0'], check=True)
for address in ('192.0.2.3', '192.0.2.5', '192.0.2.6'):
    subprocess.run(['/usr/bin/ip', 'address', 'add', address + '/32', 'dev', 'slon-test0'], check=True)
subprocess.run(['/usr/bin/ip', 'link', 'set', 'slon-test0', 'up'], check=True)
with tempfile.TemporaryDirectory(prefix='slon-netns-check-') as directory:
    root = Path(directory)
    # Host root-owned files are unmapped in a user namespace. Give sshd a
    # private, correctly owned privilege-separation directory for validation.
    empty = root / 'empty'
    empty.mkdir(mode=0o755)
    subprocess.run(['/usr/bin/mount', '--bind', str(empty), '/usr/share/empty.sshd'], check=True)
    host = root / 'host'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(host)], check=True)
    user = pwd.getpwuid(os.getuid()).pw_name
    config, firewall, authorized = root / 'sshd', root / 'nft', root / 'keys'
    config.write_text(f'Port 2222\nListenAddress 127.0.0.1\nHostKey {host}\n'
        f'AllowUsers {user}@127.0.0.1 {user}@192.0.2.4\n'
        'ForceCommand /usr/bin/python3 /fixture/server/slon.py\n')
    firewall.write_text('table inet slon_lan {\n chain input {\n'
        '  type filter hook input priority 0; policy accept;\n'
        '  tcp dport 2222 ip saddr != { 192.0.2.4 } drop\n }\n}\n')
    authorized.write_text(key(1) + ' existing\n')
    subprocess.run(['/usr/bin/nft', '-f', str(firewall)], check=True)
    initial = [path.read_text() for path in (config, firewall, authorized)]
    fail_reload = False
    live_sshd = None
    def run(args, input_text=None):
        global fail_reload, live_sshd
        if args[0] == '/usr/bin/systemctl':
            if fail_reload:
                fail_reload = False
                raise subprocess.CalledProcessError(1, args)
            if live_sshd is not None:
                os.kill(live_sshd.pid, signal.SIGHUP)
                time.sleep(.2)
            return subprocess.CompletedProcess(args, 0, stdout='')
        try:
            return device_admin.run_command(args, input_text)
        except subprocess.CalledProcessError as error:
            print(error.stderr, file=sys.stderr)
            raise
    manager = device_admin.EndpointManager(config, firewall, authorized, run)
    manager.register(user, 'a' * 32, key(2), '192.0.2.3')
    live = subprocess.check_output(['/usr/bin/nft', 'list', 'table', 'inet', 'slon_lan'], text=True)
    assert '192.0.2.3' in live
    def connect_from(address):
        with socket.socket() as client:
            client.settimeout(.5)
            client.bind((address, 0))
            try:
                client.connect(('192.0.2.1', 2222))
                return True
            except OSError:
                return False
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(('0.0.0.0', 2222))
    listener.listen()
    assert connect_from('192.0.2.3')
    assert not connect_from('192.0.2.5')
    assert 'slon-pending-' + 'a' * 32 in authorized.read_text()
    manager.commit('a' * 32)
    assert 'slon-device-' + 'a' * 32 in authorized.read_text()
    manager.revoke('a' * 32)
    assert authorized.read_text() == initial[2]
    # A reload error must restore both the files and the live nft table.
    previous = [path.read_text() for path in (config, firewall, authorized)]
    fail_reload = True
    try:
        manager.register(user, 'b' * 32, key(3), '192.0.2.5')
        raise AssertionError('Expected simulated reload failure')
    except subprocess.CalledProcessError:
        pass
    assert [path.read_text() for path in (config, firewall, authorized)] == previous
    live = subprocess.check_output(['/usr/bin/nft', 'list', 'table', 'inet', 'slon_lan'], text=True)
    assert '192.0.2.5' not in live
    assert '192.0.2.3' in live
    assert connect_from('192.0.2.3')
    assert not connect_from('192.0.2.5')
    # Address recovery uses the same real nft/sshd checks, but only for an
    # already confirmed key; a failed reload must leave the live policy intact.
    device_admin.AuthorizedDevices(authorized).add('c' * 32, key(4))
    policy = AddressPolicy(config, firewall, authorized, root / 'policy.lock', run)
    saved = [path.read_text() for path in (config, firewall, authorized)]
    fail_reload = True
    try:
        policy.allow(user, '192.0.2.5', key(4))
        raise AssertionError('Expected simulated reload failure')
    except subprocess.CalledProcessError:
        pass
    assert [path.read_text() for path in (config, firewall, authorized)] == saved
    assert not connect_from('192.0.2.5')
    assert policy.allow(user, '192.0.2.5', key(4))
    assert connect_from('192.0.2.5')
    assert connect_from('192.0.2.3')
    # Simulate interruption after writing one of the files. Offline startup
    # recovers through the same helper path without reloading a stopped sshd.
    old_sshd, old_firewall = config.read_text(), firewall.read_text()
    new_sshd = old_sshd.replace(f'{user}@192.0.2.5', f'{user}@192.0.2.5 {user}@192.0.2.6')
    new_firewall = old_firewall.replace('192.0.2.5 }', '192.0.2.5, 192.0.2.6 }')
    policy.manager._write_journal(dict(old_sshd=old_sshd, new_sshd=new_sshd,
        old_firewall=old_firewall, new_firewall=new_firewall))
    config.write_text(new_sshd)
    assert device_admin.recover_address(manager, reload_sshd=False)
    assert config.read_text() == old_sshd and firewall.read_text() == old_firewall
    assert connect_from('192.0.2.3') and connect_from('192.0.2.5')
    # Real TCP proof from a newly assigned address through policy and live nft.
    phone_private = root / 'phone-signing.pem'
    subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(phone_private)], check=True)
    public = subprocess.check_output(['openssl', 'pkey', '-in', str(phone_private), '-pubout', '-outform', 'DER'])
    phone_key = 'ssh-ed25519 ' + base64.b64encode(b'\0\0\0\x0bssh-ed25519\0\0\0\x20' + public[-32:]).decode()
    device_admin.AuthorizedDevices(authorized).add('d' * 32, phone_key)
    interfaces = json.loads(device_admin.run_command(['/usr/bin/ip', '-j', '-4', 'address', 'show']).stdout)
    receiver = make_server(user, '192.0.2.1', interfaces, sshd=config, firewall=firewall,
                           keys=authorized, lock=root / 'policy.lock', runner=run, port=0)
    thread = threading.Thread(target=receiver.serve_forever, daemon=True)
    thread.start()
    def request(body):
        with socket.socket() as connection:
            connection.settimeout(4)
            connection.bind(('192.0.2.6', 0))
            connection.connect(receiver.server_address)
            connection.sendall(json.dumps(body).encode() + b'\n')
            with connection.makefile('rb') as stream:
                return json.loads(stream.readline())
    try:
        assert not connect_from('192.0.2.6')
        proof = request({'action': 'challenge', 'key': phone_key})
        message = base64.urlsafe_b64decode(proof['message'] + '=' * (-len(proof['message']) % 4))
        msg_file = root / 'proof-message'
        msg_file.write_bytes(message)
        signature = subprocess.check_output(['openssl', 'pkeyutl', '-sign', '-inkey', str(phone_private),
                                             '-rawin', '-in', str(msg_file)])
        signed = base64.urlsafe_b64encode(signature).decode().rstrip('=')
        assert request({'action': 'prove', 'token': proof['token'], 'signature': signed}) == {'ok': True}
        assert connect_from('192.0.2.6')
        assert request({'action': 'prove', 'token': proof['token'], 'signature': signed}) == {'error': 'Request rejected'}
    finally:
        receiver.shutdown()
        receiver.server_close()
        thread.join()
    if os.environ.get('SLON_TEST_MAPPED_IDS') == '1':
        # Validate that the same signed proof makes a real SSH login possible.
        # This sshd, its keys, and its network namespace are disposable.
        listener.close()
        subprocess.run(['/usr/bin/ip', 'address', 'add', '192.0.2.7/32', 'dev', 'slon-test0'], check=True)
        second_private = root / 'second-phone.pem'
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', str(second_private)], check=True)
        second_private.chmod(0o600)
        second_key = subprocess.check_output(['ssh-keygen', '-y', '-f', str(second_private)], text=True).strip()
        device_admin.AuthorizedDevices(authorized).add('e' * 32, second_key)
        # Host root is locked. Replace shadow only in this private mount
        # namespace; password and interactive authentication remain disabled.
        shadow = root / 'shadow'
        shadow.write_text('root:unused-test-hash:0:0:99999:7:::\n')
        shadow.chmod(0o600)
        subprocess.run(['/usr/bin/mount', '--bind', str(shadow), '/etc/shadow'], check=True)
        config.write_text(config.read_text().replace('ListenAddress 127.0.0.1', 'ListenAddress 0.0.0.0')
            .replace('ForceCommand /usr/bin/python3 /fixture/server/slon.py', 'ForceCommand /bin/echo SLON_TEST_SSH')
            + f'AuthorizedKeysFile {authorized}\nStrictModes no\nPermitRootLogin yes\nUsePAM no\n'
              f'PasswordAuthentication no\nKbdInteractiveAuthentication no\nPidFile {root}/sshd.pid\n')
        ssh_log = (root / 'sshd-log').open('w+')
        live_sshd = subprocess.Popen(['/usr/bin/sshd', '-D', '-e', '-f', str(config)], stdout=ssh_log, stderr=ssh_log)
        try:
            time.sleep(.5)
            if live_sshd.poll() is not None:
                ssh_log.seek(0)
                raise RuntimeError('Test sshd failed: ' + ssh_log.read())
            def ssh_login():
                return subprocess.run(['/usr/bin/ssh', '-F', '/dev/null', '-b', '192.0.2.7', '-i', str(second_private),
                    '-p', '2222', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
                    '-o', 'UserKnownHostsFile=/dev/null', '-o', 'ConnectTimeout=2',
                    f'{user}@192.0.2.1'], capture_output=True, text=True, timeout=5)
            assert ssh_login().returncode != 0
            interfaces = json.loads(device_admin.run_command(['/usr/bin/ip', '-j', '-4', 'address', 'show']).stdout)
            receiver = make_server(user, '192.0.2.1', interfaces, sshd=config, firewall=firewall,
                                   keys=authorized, lock=root / 'policy.lock', runner=run, port=0)
            thread = threading.Thread(target=receiver.serve_forever, daemon=True)
            thread.start()
            def second_request(body):
                with socket.socket() as connection:
                    connection.settimeout(4)
                    connection.bind(('192.0.2.7', 0))
                    connection.connect(receiver.server_address)
                    connection.sendall(json.dumps(body).encode() + b'\n')
                    with connection.makefile('rb') as stream:
                        return json.loads(stream.readline())
            try:
                proof = second_request({'action': 'challenge', 'key': second_key})
                invalid = base64.urlsafe_b64encode(bytes(64)).decode().rstrip('=')
                assert second_request({'action': 'prove', 'token': proof['token'], 'signature': invalid}) == {'error': 'Request rejected'}
                assert ssh_login().returncode != 0
                proof = second_request({'action': 'challenge', 'key': second_key})
                message = base64.urlsafe_b64decode(proof['message'] + '=' * (-len(proof['message']) % 4))
                msg_file.write_bytes(message)
                signature = subprocess.check_output(['openssl', 'pkeyutl', '-sign', '-inkey', str(second_private),
                                                     '-rawin', '-in', str(msg_file)])
                signed = base64.urlsafe_b64encode(signature).decode().rstrip('=')
                assert second_request({'action': 'prove', 'token': proof['token'], 'signature': signed}) == {'ok': True}
                login = ssh_login()
                if login.returncode or 'SLON_TEST_SSH' not in login.stdout:
                    ssh_log.flush()
                    ssh_log.seek(0)
                    raise RuntimeError('SSH login failed: ' + login.stderr + ssh_log.read())
                print('Real SSH login succeeded only after verified address recovery.')
            finally:
                receiver.shutdown()
                receiver.server_close()
                thread.join()
        finally:
            live_sshd.terminate()
            live_sshd.wait(timeout=10)
            live_sshd = None
            ssh_log.close()
    else:
        listener.close()
    # Real interface address changes drive listener creation and closure.
    with selectors.DefaultSelector() as selector:
        def factory(user_arg, address, interfaces, **kwargs):
            return make_server(user_arg, address, interfaces, sshd=config, firewall=firewall,
                               keys=authorized, lock=root / 'policy.lock', runner=run, port=0, **kwargs)
        listeners = InterfaceListeners(user, 'slon-test0', selector, factory=factory)
        def interfaces():
            return json.loads(device_admin.run_command(['/usr/bin/ip', '-j', '-4', 'address', 'show']).stdout)
        try:
            listeners.refresh(interfaces())
            assert '192.0.2.1' in listeners.servers
            subprocess.run(['/usr/bin/ip', 'address', 'add', '192.0.2.9/24', 'dev', 'slon-test0'], check=True)
            listeners.refresh(interfaces())
            assert '192.0.2.9' in listeners.servers
            subprocess.run(['/usr/bin/ip', 'address', 'del', '192.0.2.9/24', 'dev', 'slon-test0'], check=True)
            listeners.refresh(interfaces())
            assert '192.0.2.9' not in listeners.servers
        finally:
            listeners.close()
print('Isolated real nft and sshd configuration checks passed.')
