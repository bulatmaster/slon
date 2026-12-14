#!/usr/bin/env python3
"""Exercise QR scanning and SSH pairing in an isolated Android emulator."""
import json
import os
from pathlib import Path
import queue
import re
import select
import socket
import subprocess
import tempfile
import threading
import time
import uuid
import xml.etree.ElementTree as ET

repo = Path(__file__).resolve().parents[2]
sdk = Path.home() / 'Android/Sdk'
runtime = Path.home() / '.local/opt/slon-flutter/runtime'
apk = Path(os.environ.get('SLON_ANDROID_TEST_APK', str(repo / 'outputs/SLON-0.4.28-56.apk')))
adb = str(sdk / 'platform-tools/adb')
package = 'ru.bulat.slon'
test_root = Path.home() / '.cache/slon/android-tests'
test_root.mkdir(parents=True, exist_ok=True)


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def available(port):
    with socket.socket() as sock:
        return sock.connect_ex(('127.0.0.1', port)) != 0


def wait_until(predicate, description, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(1)
    raise RuntimeError('Timed out: ' + description)


with tempfile.TemporaryDirectory(prefix='slon-android-qr-', dir=test_root) as directory:
    root = Path(directory)
    avd_home = root / 'avds'
    avd_home.mkdir()
    name = 'slon_qr_' + uuid.uuid4().hex[:8]
    env = {**os.environ, 'ANDROID_AVD_HOME': str(avd_home), 'ANDROID_USER_HOME': str(root / 'android')}
    env.pop('TMUX', None)
    env.pop('SSH_ORIGINAL_COMMAND', None)
    devices = subprocess.check_output([adb, 'devices'], text=True)
    port = next(p for p in range(5560, 5680, 2) if f'emulator-{p}' not in devices and
                all(available(x) for x in (p, p + 1)))
    serial = f'emulator-{port}'
    def device(*args, check=True, timeout=60):
        return subprocess.run([adb, '-s', serial, *args], env=env, text=True,
                              capture_output=True, check=check, timeout=timeout)
    def tmux(*args, check=True):
        return subprocess.run(['tmux', '-L', name, *args], env=env, text=True,
                              capture_output=True, check=check, timeout=10)
    def tap_node(description, matches, timeout=45):
        found = []
        def locate():
            dumped = device('shell', 'uiautomator', 'dump', '/sdcard/slon-ui.xml', check=False, timeout=15)
            if dumped.returncode:
                return False
            data = device('shell', 'cat', '/sdcard/slon-ui.xml', check=False).stdout
            try:
                nodes = ET.fromstring(data).iter('node')
                for node in nodes:
                    if matches(node):
                        bounds = re.fullmatch(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', node.get('bounds', ''))
                        if bounds:
                            x1, y1, x2, y2 = map(int, bounds.groups())
                            found.append(((x1+x2)//2, (y1+y2)//2))
                            return True
            except ET.ParseError:
                pass
            return False
        wait_until(locate, 'UI element ' + description, timeout)
        device('shell', 'input', 'tap', str(found[0][0]), str(found[0][1]))
    def tap_label(label, timeout=45):
        tap_node(label, lambda node: label in (node.get('text', '') + node.get('content-desc', '')), timeout)
    def tap_permission(suffix):
        tap_node(suffix, lambda node: node.get('resource-id', '').endswith(':id/' + suffix))
    subprocess.run([str(sdk / 'cmdline-tools/latest/bin/avdmanager'), 'create', 'avd', '-n', name,
                    '-k', 'system-images;android-35;google_apis;x86_64', '-p', str(root / 'device')],
                   input='no\n', text=True, env=env, capture_output=True, check=True, timeout=60)
    host = root / 'host'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(host)], check=True)
    fingerprint = subprocess.check_output(['ssh-keygen', '-lf', str(host.with_suffix('.pub')), '-E', 'sha256'], text=True).split()[1]
    authorized = root / 'authorized_keys'
    authorized.touch(mode=0o600)
    ssh_port = free_port()
    ssh_config = root / 'sshd_config'
    revoke_fixture = os.environ.get('SLON_ANDROID_REVOKE_FIXTURE') == '1'
    force_command = f'/usr/bin/python3 {runtime}/server/slon.py'
    if revoke_fixture:
        wrapper = root / 'server.py'
        wrapper.write_text('import functools, runpy, sys\nfrom pathlib import Path\n'
            f'sys.path.insert(0, {str(runtime / "server")!r})\n'
            'import session_auth\n'
            f'session_auth.authorized = functools.partial(session_auth.authorized, key_file=Path({str(authorized)!r}))\n'
            f'runpy.run_path({str(runtime / "server/slon.py")!r}, run_name="__main__")\n')
        force_command = f'/usr/bin/python3 {wrapper}'
    ssh_config.write_text(f'Port {ssh_port}\nListenAddress 127.0.0.1\nHostKey {host}\n'
        f'PidFile {root}/sshd.pid\nAuthorizedKeysFile {authorized}\nStrictModes no\nUsePAM no\n'
        f'PasswordAuthentication no\n{"ExposeAuthInfo yes" if revoke_fixture else ""}\nForceCommand {force_command}\n'
        f'SetEnv HOME={root} SLON_SOCKET={name} SLON_SESSION=test SLON_TMUX_CONFIG=/dev/null '
        f'TABBY_STATE_DIR={root}/state TABBY_RUNTIME_PREFIX={name}-\n')
    ssh_log = (root / 'sshd.log').open('w')
    sshd = subprocess.Popen(['/usr/bin/sshd', '-D', '-e', '-f', str(ssh_config)], env=env,
                            stdout=ssh_log, stderr=subprocess.STDOUT)
    managed = os.environ.get('SLON_ANDROID_MANAGED_FIXTURE') == '1' or revoke_fixture
    pairing_env = dict(env)
    if managed:
        (root / '.ssh/slon').mkdir(parents=True)
        (root / '.ssh/slon/ssh_host_ed25519_key.pub').write_text(host.with_suffix('.pub').read_text())
        (root / 'fixture_sshd').write_text(
            f'Port 2222\nAllowUsers {os.environ["USER"]}@127.0.0.1\n'
            'ForceCommand /usr/bin/python3 /fixture/server/slon.py\n')
        (root / 'fixture_firewall').write_text(
            'table inet slon_lan {\ntcp dport 2222 ip saddr != { 192.168.77.4 } drop\n}\n')
        pairing_env.update(HOME=str(root), SLON_TEST_ROOT=str(root),
                           SLON_TEST_RUNTIME=str(runtime), SLON_TEST_PORT=str(ssh_port))
        pair_command = ['python3', str(repo / 'tests/fixtures/android_pairing_server.py')]
    else:
        pair_command = ['python3', str(runtime / 'server/pairing_server.py'), '--address', '127.0.0.1']
    pairing_log = (root / 'pairing.log').open('w')
    pairing = subprocess.Popen(pair_command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=pairing_log, text=True, bufsize=1, env=pairing_env)
    events = queue.Queue()
    def read_events():
        for line in pairing.stdout:
            try:
                events.put(json.loads(line))
            except ValueError:
                pass
    threading.Thread(target=read_events, daemon=True).start()
    virtual = None
    second_client = None
    log = (root / 'emulator.log').open('w')
    try:
        ready = events.get(timeout=20)
        if ready.get('event') != 'ready':
            raise RuntimeError('Pairing server did not start')
        ready['address'] = '10.0.2.2'
        raw_qr, qr = root / 'raw-invitation.png', root / 'invitation.png'
        # The emulator's image camera crops the right side in portrait mode.
        # Place the code in the left half of a white square frame.
        subprocess.run(['qrencode', '-o', str(raw_qr), '-s', '6', '-m', '40'],
                       input=json.dumps(ready).encode(), check=True)
        subprocess.run(['ffmpeg', '-v', 'error', '-i', str(raw_qr), '-vf',
                        'pad=2*iw:2*ih:0:ih/2:white', '-frames:v', '1',
                        '-threads', '1', str(qr)], check=True)
        virtual = subprocess.Popen([str(sdk / 'emulator/emulator'), '-avd', name, '-port', str(port),
            '-no-window', '-no-audio', '-no-snapshot', '-no-boot-anim', '-gpu', 'swiftshader_indirect',
            '-memory', '2048', '-camera-back', 'imagefile:' + str(qr)], env=env, stdout=log, stderr=subprocess.STDOUT)
        def booted():
            if virtual.poll() is not None:
                raise RuntimeError('Android emulator stopped')
            return device('shell', 'getprop', 'sys.boot_completed', check=False, timeout=10).stdout.strip() == '1'
        wait_until(booted, 'Android boot', 180)
        device('root')
        device('wait-for-device')
        device('install', str(apk), timeout=120)
        permissions = device('shell', 'dumpsys', 'package', package).stdout
        if 'android.permission.CAMERA: granted=true' in permissions:
            raise RuntimeError('Camera permission was granted before scanning')
        device('shell', 'am', 'start', '-n', package + '/.MainActivity')
        for attempt in range(3):
            tap_label('Подключить компьютер')
            try:
                tap_label('Сканировать QR-код', timeout=8)
                break
            except RuntimeError:
                if attempt == 2:
                    raise
        if os.environ.get('SLON_ANDROID_DENY_CAMERA') == '1':
            tap_permission('permission_deny_button')
            tap_label('Повторить доступ к камере')
        tap_permission('permission_allow_foreground_only_button')
        if 'android.permission.CAMERA: granted=true' not in device('shell', 'dumpsys', 'package', package).stdout:
            raise RuntimeError('Camera permission was not granted by the prompt')
        approval = events.get(timeout=60)
        if approval.get('event') != 'approval':
            raise RuntimeError('QR scan did not request approval')
        if not managed:
            authorized.write_text(approval['public_key'] + '\n')
        pairing.stdin.write(json.dumps({'action': 'approve'}) + '\n')
        pairing.stdin.flush()
        if managed:
            if events.get(timeout=15).get('event') != 'local_only':
                raise RuntimeError('Expected local-only registration')
        else:
            if events.get(timeout=10).get('event') != 'approved':
                raise RuntimeError('Pairing approval failed')
            profile = {'localHost': '10.0.2.2', 'localPort': ssh_port, 'host': '10.0.2.2', 'port': ssh_port,
                       'user': os.environ['USER'], 'hostFingerprint': fingerprint, 'jumpHost': '',
                       'jumpPort': 22, 'jumpUser': '', 'jumpFingerprint': ''}
            pairing.stdin.write(json.dumps({'action': 'finish', 'profile': profile}) + '\n')
            pairing.stdin.flush()
        if events.get(timeout=15).get('event') != 'ready_for_device':
            raise RuntimeError('Pairing profile was not delivered')
        if managed and os.environ.get('SLON_ANDROID_CANCEL_FAIL_FIXTURE') == '1':
            tap_label('Отменить привязку')
            tap_label('Не удалось подтвердить отмену')
            entries = json.loads((root / '.local/state/slon/devices.json').read_text())['devices']
            if len(entries) != 1 or not entries[0].get('provisional') or 'slon-pending-' not in authorized.read_text():
                raise RuntimeError('Unconfirmed rollback unexpectedly discarded the pending device')
            print('Android: failed rollback was not acknowledged and pending pairing was preserved.')
            raise SystemExit(0)
        if managed and os.environ.get('SLON_ANDROID_CANCEL_FIXTURE') == '1':
            tap_label('Отменить привязку')
            if events.get(timeout=20).get('event') != 'cancelled':
                raise RuntimeError('Pairing cancellation was not confirmed')
            if 'slon-pending-' in authorized.read_text() or 'slon-device-' in authorized.read_text():
                raise RuntimeError('Cancellation was acknowledged before SSH key removal')
            entries = json.loads((root / '.local/state/slon/devices.json').read_text())['devices']
            if entries:
                raise RuntimeError('Cancelled device remains in registry')
            if ('192.168.77.3' in (root / 'fixture_sshd').read_text() or
                    '192.168.77.3' in (root / 'fixture_firewall').read_text()):
                raise RuntimeError('Cancellation was acknowledged before network rollback')
            if '192.168.77.4' not in (root / 'fixture_firewall').read_text():
                raise RuntimeError('Existing firewall address was removed')
            print('Android: interrupted managed pairing cancelled and temporary SSH access removed.')
            raise SystemExit(0)
        if events.get(timeout=40).get('event') != 'paired':
            raise RuntimeError('Device did not acknowledge pairing')
        if managed and os.environ.get('SLON_ANDROID_FORGET_FIXTURE') == '1':
            tap_label('Начать новую привязку')
            tap_label('Продолжить')
            # The emulator camera immediately rescans the already-used code.
            # Its ordinary retry button confirms there is no pending profile.
            tap_label('Сканировать снова')
            entries = json.loads((root / '.local/state/slon/devices.json').read_text())['devices']
            if len(entries) != 1 or entries[0].get('provisional'):
                raise RuntimeError('Confirmed device was unexpectedly changed')
            print('Android: abandoned pending confirmation and returned to QR scanning.')
            raise SystemExit(0)
        if managed and os.environ.get('SLON_ANDROID_LOST_ACK_FIXTURE') == '1':
            tap_label('Повторить подтверждение')
        if managed:
            entries = json.loads((root / '.local/state/slon/devices.json').read_text())['devices']
            keys = authorized.read_text()
            if len(entries) != 1 or entries[0].get('provisional') or 'slon-device-' not in keys or 'slon-pending-' in keys:
                raise RuntimeError('Managed registration was not committed')
        wait_until(lambda: tmux('show-option', '-t', 'test', '-qv', '@slon_device', check=False).stdout.strip() == 'mobile',
                   'paired device takes terminal control', 60)
        device('shell', 'input', 'tap', '100', '100')
        device('shell', 'input', 'text', 'SLON_QR_TEST')
        wait_until(lambda: 'SLON_QR_TEST' in tmux('capture-pane', '-p', '-t', 'test', check=False).stdout,
                   'terminal input after QR pairing', 30)
        previous_owner = tmux('show-option', '-t', 'test', '-qv', '@slon_owner').stdout.strip()
        device('shell', 'am', 'force-stop', package)
        accepted = (root / 'sshd.log').read_text().count('Accepted publickey')
        device('shell', 'am', 'start', '-n', package + '/.MainActivity')
        wait_until(lambda: (root / 'sshd.log').read_text().count('Accepted publickey') > accepted,
                   'automatic reconnection after QR pairing', 60)
        wait_until(lambda: tmux('show-option', '-t', 'test', '-qv', '@slon_owner', check=False).stdout.strip()
                   not in ('', previous_owner), 'terminal control after restart', 60)
        if 'SLON_QR_TEST' not in tmux('capture-pane', '-p', '-t', 'test').stdout:
            raise RuntimeError('Terminal content was lost after restart')
        if revoke_fixture:
            second = root / 'second-phone'
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(second)], check=True)
            other_key = second.with_suffix('.pub').read_text()
            with authorized.open('a') as stream:
                stream.write(other_key)
            second_client = subprocess.Popen(['ssh', '-F', '/dev/null', '-o', 'BatchMode=yes',
                '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=no',
                '-o', 'UserKnownHostsFile=/dev/null', '-o', 'LogLevel=ERROR', '-i', str(second),
                '-p', str(ssh_port), os.environ['USER'] + '@127.0.0.1', 'watch'],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            ready, _, _ = select.select([second_client.stdout], [], [], 20)
            if not ready or not second_client.stdout.readline().startswith(b'{'):
                raise RuntimeError('Second device did not connect')
            authorized.write_text(other_key)
            wait_until(lambda: tmux('show-option', '-t', 'test', '-qv', '@slon_owner', check=False).stdout.strip() == '',
                       'revoked Android terminal disconnects', 30)
            if second_client.poll() is not None:
                raise RuntimeError('Revoking Android disconnected the other device')
            if 'SLON_QR_TEST' not in tmux('capture-pane', '-p', '-t', 'test').stdout:
                raise RuntimeError('Revoking Android lost the terminal session')
            accepted = (root / 'sshd.log').read_text().count('Accepted publickey')
            device('shell', 'am', 'force-stop', package)
            device('shell', 'am', 'start', '-n', package + '/.MainActivity')
            time.sleep(8)
            if (root / 'sshd.log').read_text().count('Accepted publickey') != accepted:
                raise RuntimeError('Revoked Android reconnected after restart')
            if tmux('show-option', '-t', 'test', '-qv', '@slon_owner', check=False).stdout.strip():
                raise RuntimeError('Revoked Android regained terminal control')
            if second_client.poll() is not None:
                raise RuntimeError('Second device disconnected after Android restart')
            print('Android: revoked phone lost control and could not reconnect after restart; '
                  'another SSH device and tmux remained active.', flush=True)
        print('Android: camera QR scan, confirmation, SSH pairing, input and reconnection passed.')
    except Exception:
        print('Isolated pairing log:', (root / 'pairing.log').read_text()[-2000:])
        if (root / 'sshd.log').exists():
            print('Isolated SSH log:', (root / 'sshd.log').read_text()[-2000:])
        if virtual is not None and virtual.poll() is None:
            data = subprocess.run([adb, '-s', serial, 'exec-out', 'screencap', '-p'], env=env,
                                  capture_output=True, timeout=15).stdout
            if data:
                Path('/tmp/slon-android-qr-debug.png').write_bytes(data)
                print('Test screenshot saved to /tmp/slon-android-qr-debug.png')
        raise
    finally:
        if second_client is not None:
            if second_client.poll() is None:
                second_client.terminate()
            second_client.wait(timeout=10)
            second_client.stdout.close()
            second_client.stderr.close()
        if virtual is not None:
            device('emu', 'kill', check=False, timeout=15)
            if virtual.poll() is None:
                virtual.terminate()
            try:
                virtual.wait(timeout=15)
            except subprocess.TimeoutExpired:
                virtual.kill()
                virtual.wait()
        if pairing.poll() is None:
            pairing.terminate()
            pairing.wait(timeout=10)
        if sshd.poll() is None:
            sshd.terminate()
            sshd.wait(timeout=10)
        tmux('kill-server', check=False)
        ssh_log.close()
        pairing_log.close()
        log.close()
