#!/usr/bin/env python3
"""Install and upgrade SLON in an isolated emulator with a temporary SSH host."""
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET

repo = Path(__file__).resolve().parents[2]
sdk = Path.home() / 'Android/Sdk'
runtime = Path.home() / '.local/opt/slon-flutter/runtime'
package = 'ru.bulat.slon'
image = 'system-images;android-35;google_apis;x86_64'
old_apk = Path(os.environ.get('SLON_ANDROID_OLD_APK', str(repo / 'outputs/SLON-0.4.10-38.apk')))
new_apk = Path(os.environ.get('SLON_ANDROID_TEST_APK', str(repo / 'outputs/SLON-0.4.26-54.apk')))
adb = str(sdk / 'platform-tools/adb')
avdmanager = str(sdk / 'cmdline-tools/latest/bin/avdmanager')
emulator = str(sdk / 'emulator/emulator')


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def port_available(port):
    with socket.socket() as sock:
        return sock.connect_ex(('127.0.0.1', port)) != 0


def wait_until(predicate, description, timeout=180):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(1)
    raise RuntimeError('Timed out: ' + description)


test_root = Path.home() / '.cache/slon/android-tests'
test_root.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix='slon-android-test-', dir=test_root) as directory:
    root = Path(directory)
    avd_home = root / 'avds'
    avd_home.mkdir()
    name = 'slon_test_' + uuid.uuid4().hex[:8]
    env = {**os.environ, 'ANDROID_AVD_HOME': str(avd_home), 'ANDROID_USER_HOME': str(root / 'android')}
    env.pop('TMUX', None)
    env.pop('SSH_ORIGINAL_COMMAND', None)
    available = subprocess.check_output([adb, 'devices'], text=True)
    port = next(p for p in range(5560, 5680, 2) if f'emulator-{p}' not in available and
                all(port_available(x) for x in (p, p + 1)))
    serial = f'emulator-{port}'
    def device(*args, check=True, timeout=60):
        return subprocess.run([adb, '-s', serial, *args], env=env, text=True,
                              capture_output=True, check=check, timeout=timeout)
    def tmux(*args, check=True):
        return subprocess.run(['tmux', '-L', name, *args], env=env, text=True, capture_output=True,
                              check=check, timeout=10)
    def ui_snapshot():
        result = device('shell', 'uiautomator', 'dump', '/sdcard/slon-ui.xml', check=False, timeout=15)
        if result.returncode:
            return ''
        return device('shell', 'cat', '/sdcard/slon-ui.xml', check=False).stdout
    subprocess.run([avdmanager, 'create', 'avd', '-n', name, '-k', image, '-p', str(root / 'device')],
                   input='no\n', text=True, env=env, capture_output=True, check=True, timeout=60)
    log = (root / 'emulator.log').open('w')
    reject_identity = os.environ.get('SLON_ANDROID_HOST_IDENTITY_REJECT') == '1'
    host_identity = os.environ.get('SLON_ANDROID_HOST_IDENTITY') == '1' or reject_identity
    virtual = subprocess.Popen([emulator, '-avd', name, '-port', str(port), '-no-window',
        '-no-audio', '-no-snapshot', '-no-boot-anim', '-gpu', 'swiftshader_indirect', '-memory', '2048',
        *(['-writable-system'] if host_identity else [])],
        env=env, stdout=log, stderr=subprocess.STDOUT)
    sshd = ssh_log = desktop = desktop_log = relay_sshd = relay_log = recovery = recovery_log = None
    try:
        def booted():
            if virtual.poll() is not None:
                raise RuntimeError('Emulator stopped: ' + (root / 'emulator.log').read_text()[-3000:])
            return device('shell', 'getprop', 'sys.boot_completed', check=False, timeout=10).stdout.strip() == '1'
        wait_until(booted, 'Android boot')
        print('Android emulator booted.', flush=True)
        device('root')
        device('wait-for-device')
        if device('shell', 'id', '-u').stdout.strip() != '0':
            raise RuntimeError('The isolated emulator image does not support adb root')
        device('logcat', '-G', '16M')
        device('logcat', '-c')
        full_desktop = os.environ.get('SLON_ANDROID_FULL_DESKTOP') == '1'
        recovery_relay_fallback = os.environ.get('SLON_ANDROID_RECOVERY_RELAY_FALLBACK') == '1'
        relay_fallback = os.environ.get('SLON_ANDROID_RELAY_FALLBACK') == '1' or recovery_relay_fallback
        address_recovery = os.environ.get('SLON_ANDROID_ADDRESS_RECOVERY') == '1' or host_identity
        recovery_upgrade = os.environ.get('SLON_ANDROID_RECOVERY_UPGRADE') == '1'
        cold_start = os.environ.get('SLON_ANDROID_COLD_START') == '1'
        if recovery_relay_fallback and (address_recovery or recovery_upgrade):
            raise RuntimeError('Recovery success and rejected recovery are separate test scenarios')
        if recovery_upgrade:
            address_recovery = True
        if host_identity:
            remount = device('remount', check=False, timeout=60)
            if 'reboot your device' in (remount.stdout + remount.stderr).lower():
                device('reboot', timeout=30)
                device('wait-for-device', timeout=120)
                wait_until(booted, 'Android reboot for isolated hosts file')
                device('root')
                device('wait-for-device')
                remount = device('remount', check=False, timeout=60)
            if remount.returncode or 'remount succeeded' not in (remount.stdout + remount.stderr).lower():
                raise RuntimeError('Cannot prepare isolated emulator hosts file: ' + remount.stdout + remount.stderr)
            hosts = root / 'emulator-hosts'
            device('pull', '/system/etc/hosts', str(hosts))
            with hosts.open('a') as stream:
                stream.write('\n10.0.2.2 slon-fixture.local\n')
            device('push', str(hosts), '/system/etc/hosts')
        first_apk = new_apk if (os.environ.get('SLON_ANDROID_STRESS_FAST') == '1'
                                or os.environ.get('SLON_ANDROID_TAKEOVER') == '1'
                                or full_desktop or relay_fallback or address_recovery or cold_start) else old_apk
        if recovery_upgrade:
            first_apk = repo / 'outputs/SLON-0.4.20-48.apk'
        device('install', str(first_apk), timeout=120)
        print('Initial release installed:', first_apk.name, flush=True)
        launch = device('shell', 'am', 'start', '-n', package + '/.MainActivity')
        if 'Error' in launch.stdout or 'Error' in launch.stderr:
            raise RuntimeError('Initial application launch failed: ' + launch.stdout + launch.stderr)
        wait_until(lambda: bool(device('shell', 'pidof', package, check=False).stdout.strip()), 'initial app launch', 40)
        if os.environ.get('SLON_ANDROID_STRESS_FAST') != '1':
            wait_until(lambda: 'Подключить компьютер' in ui_snapshot(), 'initial Flutter screen', 45)
        device('shell', 'am', 'force-stop', package)

        host, phone = root / 'host', root / 'phone'
        for key in (host, phone):
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True)
        identity_key = host
        if reject_identity:
            identity_key = root / 'wrong-host'
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(identity_key)], check=True)
        public = phone.with_suffix('.pub').read_text()
        authorized = root / 'authorized_keys'
        authorized.write_text(public)
        fingerprint = subprocess.check_output(['ssh-keygen', '-lf', str(host.with_suffix('.pub')), '-E', 'sha256'], text=True).split()[1]
        ssh_port = free_port()
        config = root / 'sshd_config'
        server_runtime = runtime
        if cold_start:
            server_runtime = root / '.local/opt/slon-flutter/runtime'
            shutil.copytree(runtime, server_runtime)
            tmux_config = server_runtime / 'desktop/tmux.conf'
            tmux_config.write_text(tmux_config.read_text().replace(str(runtime), str(server_runtime)))
        tmux_override = '' if cold_start else 'SLON_TMUX_CONFIG=/dev/null '
        config.write_text(f'Port {ssh_port}\nListenAddress 127.0.0.1\nHostKey {host}\n'
            f'PidFile {root}/sshd.pid\nAuthorizedKeysFile {authorized}\nStrictModes no\nUsePAM no\n'
            f'PasswordAuthentication no\nForceCommand /usr/bin/python3 {server_runtime}/server/slon.py\n'
            f'SetEnv HOME={root} SLON_SOCKET={name} SLON_SESSION=test {tmux_override}'
            f'TABBY_STATE_DIR={root}/state TABBY_RUNTIME_PREFIX={name}-\n')
        ssh_log = (root / 'sshd.log').open('w')
        if not address_recovery or recovery_upgrade:
            sshd = subprocess.Popen(['/usr/bin/sshd', '-D', '-e', '-f', str(config)], env=env,
                                    stdout=ssh_log, stderr=subprocess.STDOUT)
            wait_until(lambda: not port_available(ssh_port), 'test SSH server', 10)
        profile = {'localHost': '10.0.2.2', 'localPort': ssh_port, 'host': '10.0.2.2', 'port': ssh_port,
                   'user': os.environ['USER'], 'hostFingerprint': fingerprint, 'jumpHost': '',
                   'jumpPort': 22, 'jumpUser': '', 'jumpFingerprint': '', 'privateKey': phone.read_text()}
        if address_recovery:
            source_address = os.environ.get('SLON_ANDROID_TEST_SOURCE')
            if not source_address:
                def route_source():
                    result = device('shell', 'ip', '-4', 'route', 'get', '10.0.2.2', check=False)
                    match = re.search(r'\bsrc\s+(\d+\.\d+\.\d+\.\d+)', result.stdout)
                    return match.group(1) if match else None
                wait_until(route_source, 'emulator network route', 45)
                source_address = route_source()
            recovery_port = free_port()
            recovery_log = (root / 'recovery.log').open('w')
            recovery = subprocess.Popen(['/usr/bin/python3', str(repo / 'tests/fixtures/android_address_recovery.py'),
                str(phone.with_suffix('.pub')), str(config), str(root / 'sshd.log'), str(root / 'recovered'),
                source_address, str(recovery_port), str(ssh_port), *([str(identity_key)] if host_identity else [])], env=env,
                stdout=recovery_log, stderr=subprocess.STDOUT)
            wait_until(lambda: not port_available(recovery_port), 'test recovery service', 10)
            profile['addressRecoveryPort'] = recovery_port
            if host_identity:
                profile.update({'localHost': '10.0.2.3', 'localHostname': 'slon-fixture.local'})
        if recovery_relay_fallback:
            recovery_port = free_port()
            recovery_log = (root / 'recovery.log').open('w')
            recovery = subprocess.Popen(['/usr/bin/python3', str(repo / 'tests/fixtures/android_recovery_reject.py'),
                str(root / 'recovery-rejected'), str(recovery_port)], env=env,
                stdout=recovery_log, stderr=subprocess.STDOUT)
            wait_until(lambda: not port_available(recovery_port), 'rejecting test recovery service', 10)
            profile['addressRecoveryPort'] = recovery_port
        if relay_fallback:
            relay_key = root / 'relay_host'
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(relay_key)], check=True)
            relay_fingerprint = subprocess.check_output(['ssh-keygen', '-lf', str(relay_key.with_suffix('.pub')),
                                                         '-E', 'sha256'], text=True).split()[1]
            relay_port = free_port()
            relay_config = root / 'relay_sshd_config'
            relay_config.write_text(f'Port {relay_port}\nListenAddress 127.0.0.1\nHostKey {relay_key}\n'
                f'PidFile {root}/relay.pid\nAuthorizedKeysFile {authorized}\nStrictModes no\nUsePAM no\n'
                f'PasswordAuthentication no\nAllowTcpForwarding local\nPermitOpen 127.0.0.1:{ssh_port}\n')
            relay_log = (root / 'relay.log').open('w')
            relay_sshd = subprocess.Popen(['/usr/bin/sshd', '-D', '-e', '-f', str(relay_config)], env=env,
                                          stdout=relay_log, stderr=subprocess.STDOUT)
            wait_until(lambda: not port_available(relay_port), 'test relay', 10)
            previous = {'host': '127.0.0.1', 'port': ssh_port, 'jumpHost': '10.0.2.2',
                        'jumpPort': relay_port, 'jumpUser': os.environ['USER'], 'jumpFingerprint': relay_fingerprint}
            profile.update({**previous, 'localPort': free_port(), 'jumpPort': free_port(), 'relayFallbacks': [previous]})
        bootstrap = root / 'bootstrap.json'
        bootstrap.write_text(json.dumps(profile))
        device('push', str(bootstrap), '/data/local/tmp/slon-bootstrap.json')
        app_dir = '/data/user/0/' + package
        owner = device('shell', 'stat', '-c', '%u:%g', app_dir).stdout.strip()
        device('shell', 'mkdir', '-p', app_dir + '/files')
        device('shell', 'chown', owner, app_dir + '/files')
        device('shell', 'chmod', '700', app_dir + '/files')
        device('shell', 'cp', '/data/local/tmp/slon-bootstrap.json', app_dir + '/files/slon-bootstrap.json')
        device('shell', 'chown', owner, app_dir + '/files/slon-bootstrap.json')
        device('shell', 'chmod', '600', app_dir + '/files/slon-bootstrap.json')
        launch = device('shell', 'am', 'start', '-n', package + '/.MainActivity')
        if 'Error' in launch.stdout or 'Error' in launch.stderr:
            raise RuntimeError('Application launch failed: ' + launch.stdout + launch.stderr)
        if reject_identity:
            wait_until(lambda: (root / 'recovered.identity').exists(), 'untrusted host identity response', 60)
            time.sleep(5)
            if (root / 'recovered').exists() or 'challenge request' in (root / 'recovery.log').read_text():
                raise RuntimeError('Phone sent recovery proof to a host with the wrong SSH key')
            print('Android: wrong host identity was rejected before phone recovery proof.', flush=True)
            raise SystemExit(0)
        wait_until(lambda: tmux('has-session', '-t', '=test', check=False).returncode == 0,
                   'automatic SSH connection', 30 if address_recovery else 60)
        print('Test SSH session created.', flush=True)
        if cold_start:
            if tmux('show-options', '-gqv', '@slon_native_sidebar').stdout.strip() != '1':
                raise RuntimeError('Installed Flutter tmux configuration was not loaded')
            sid = tmux('display-message', '-p', '-t', 'test', '#{session_id}').stdout.strip()
            daemon_socket = Path('/tmp') / (name + '-tabby-daemon-' + sid + '.sock')
            wait_until(daemon_socket.exists, 'isolated Tabby daemon', 30)
            panes = tmux('list-panes', '-a', '-F', '#{pane_current_command}|#{pane_start_command}').stdout
            if 'sidebar-renderer' in panes or 'render sidebar' in panes:
                raise RuntimeError('Cold phone startup created the old terminal sidebar')
            print('Android: cold SSH startup loaded installed tmux/Tabby without a terminal sidebar.', flush=True)
        if address_recovery and not recovery_upgrade and not (root / 'recovered').is_file():
            raise RuntimeError('SSH started without a verified recovery proof')
        if host_identity and not (root / 'recovered.identity').is_file():
            raise RuntimeError('SSH started without a verified host identity exchange')
        if address_recovery and not recovery_upgrade:
            print('Android: signed address recovery started the isolated SSH endpoint.', flush=True)
        if relay_fallback and 'Accepted publickey' not in (root / 'relay.log').read_text():
            raise RuntimeError('The previous relay was not used')
        if recovery_relay_fallback:
            if not (root / 'recovery-rejected').is_file():
                raise RuntimeError('Relay used without testing failed local address recovery')
            print('Android: rejected local recovery fell back to the saved relay.', flush=True)
        wait_until(lambda: tmux('show-option', '-t', 'test', '-qv', '@slon_device', check=False).stdout.strip() == 'mobile',
                   'mobile terminal ownership', 60)
        wait_until(lambda: bool(tmux('list-clients', '-t', '=test', '-F', '#{client_tty}', check=False).stdout.strip()),
                   'mobile terminal attachment', 30)
        # tmux can report attachment before Flutter has painted the terminal.
        # Wait for the mobile controls so the tap cannot land on the previous
        # connection screen during a slow emulator startup.
        wait_until(lambda: 'Команды' in ui_snapshot(), 'visible mobile terminal', 45)
        if cold_start:
            old_window = tmux('display-message', '-p', '-t', 'test', '#{window_id}').stdout.strip()
            bounds = []
            def new_tab_button():
                try:
                    for node in ET.fromstring(ui_snapshot()).iter('node'):
                        if 'Новая вкладка' in node.get('content-desc', ''):
                            match = re.fullmatch(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', node.get('bounds', ''))
                            if match:
                                bounds[:] = [int(value) for value in match.groups()]
                                return True
                except ET.ParseError:
                    pass
                return False
            wait_until(new_tab_button, 'new tab button', 30)
            device('shell', 'input', 'tap', str((bounds[0] + bounds[2]) // 2),
                   str((bounds[1] + bounds[3]) // 2))
            wait_until(lambda: tmux('display-message', '-p', '-t', 'test', '#{window_id}',
                                    check=False).stdout.strip() not in ('', old_window),
                       'new active tab', 30)
            wait_until(lambda: len(tmux('list-windows', '-t', 'test', check=False).stdout.splitlines()) == 2,
                       'two terminal tabs', 30)
            wait_until(lambda: 'Команды' in ui_snapshot(), 'new mobile terminal', 30)
            panes = tmux('list-panes', '-a', '-F', '#{pane_current_command}|#{pane_start_command}').stdout
            if 'sidebar-renderer' in panes or 'render sidebar' in panes or not daemon_socket.exists():
                raise RuntimeError('Creating a tab broke Tabby or created the old terminal sidebar')
        else:
            device('shell', 'input', 'tap', '100', '100')
        device('shell', 'input', 'text', 'SLON_EMULATOR_TEST')
        wait_until(lambda: 'SLON_EMULATOR_TEST' in tmux('capture-pane', '-p', '-t', 'test', check=False).stdout,
                   'terminal text input', 30)
        if os.environ.get('SLON_ANDROID_TAKEOVER') == '1' or full_desktop:
            device('shell', 'input', 'keyevent', 'BACK')
            device('shell', 'input', 'tap', '28', '52')
            wait_until(lambda: 'По проектам' in ui_snapshot(), 'open session drawer', 45)
            if full_desktop:
                desktop_root = root / 'desktop'
                desktop_root.mkdir()
                desktop_env = {**env, 'SLON_DESKTOP_ROOT': str(desktop_root), 'SLON_TEST_SOCKET': name,
                               'SLON_TEST_RUNTIME': str(runtime),
                               'SLON_DESKTOP_BINARY': str(Path.home() / '.local/opt/slon-flutter/slon')}
                desktop_log = (root / 'desktop.log').open('w')
                desktop = subprocess.Popen(['/usr/bin/python3', str(repo / 'tests/fixtures/headless_desktop.py')],
                    env=desktop_env, stdout=desktop_log, stderr=subprocess.STDOUT)
                wait_until(lambda: (desktop_root / 'window-ready').exists(), 'desktop window', 45)
                wait_until(lambda: tmux('show-option', '-t', 'test', '-qv', '@slon_device', check=False).stdout.strip() == 'desktop',
                           'desktop takeover', 45)
                desktop_token = tmux('show-option', '-t', 'test', '-qv', '@slon_owner').stdout.strip()
                time.sleep(2)
                (desktop_root / 'capture').touch()
                wait_until(lambda: (desktop_root / 'captured').exists(), 'desktop screenshot', 20)
                shutil.copyfile(desktop_root / 'desktop.png', desktop_root / 'before.png')
                (desktop_root / 'capture').unlink()
                (desktop_root / 'captured').unlink()
            else:
                desktop_token = 'desktop-test-' + uuid.uuid4().hex
                desktop_env = {**env, 'HOME': str(root), 'SLON_SOCKET': name, 'SLON_SESSION': 'test',
                               'SLON_TMUX_CONFIG': '/dev/null', 'TABBY_STATE_DIR': str(root / 'state')}
                desktop = subprocess.Popen(['python3', str(runtime / 'server/local_pty.py'), desktop_token, '80', '24'],
                                           env=desktop_env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL)
                wait_until(lambda: tmux('show-option', '-t', 'test', '-qv', '@slon_owner', check=False).stdout.strip() == desktop_token,
                           'desktop takeover', 30)
            bounds = []
            def return_button():
                data = ui_snapshot()
                if 'По проектам' in data:
                    return False
                try:
                    nodes = ET.fromstring(data).iter('node')
                    for node in nodes:
                        if 'Вернуть управление' in (node.get('text', '') + node.get('content-desc', '')):
                            match = re.fullmatch(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', node.get('bounds', ''))
                            if match:
                                x1, y1, x2, y2 = map(int, match.groups())
                                bounds.append(((x1+x2)//2, (y1+y2)//2))
                                return True
                except ET.ParseError:
                    pass
                return False
            wait_until(return_button, 'mobile takeover prompt', 45)
            device('shell', 'input', 'tap', str(bounds[0][0]), str(bounds[0][1]))
            wait_until(lambda: tmux('show-option', '-t', 'test', '-qv', '@slon_owner', check=False).stdout.strip()
                       not in ('', desktop_token), 'mobile regains control', 45)
            if 'SLON_EMULATOR_TEST' not in tmux('capture-pane', '-p', '-t', 'test').stdout:
                raise RuntimeError('Terminal content was lost during control handover')
            if full_desktop:
                time.sleep(2)
                (desktop_root / 'capture').touch()
                wait_until(lambda: (desktop_root / 'captured').exists(), 'desktop takeover screen', 20)
                if os.environ.get('SLON_ANDROID_CAPTURE_DESKTOP'):
                    shutil.copyfile(desktop_root / 'desktop.png', os.environ['SLON_ANDROID_CAPTURE_DESKTOP'])
                analysis = subprocess.run(['/usr/bin/python3', str(repo / 'tests/fixtures/desktop_screenshot.py'),
                    str(desktop_root / 'before.png'), str(desktop_root / 'desktop.png')],
                    text=True, capture_output=True, timeout=15)
                if analysis.returncode:
                    raise RuntimeError('Desktop screenshot check failed: ' + analysis.stderr)
                # Click the background, away from the return-control button.
                (desktop_root / 'click').write_text('100,400')
                wait_until(lambda: (desktop_root / 'clicked').exists(), 'desktop background click', 20)
                wait_until(lambda: tmux('show-option', '-t', 'test', '-qv', '@slon_device', check=False).stdout.strip() == 'desktop',
                           'desktop regains control', 45)
                bounds.clear()
                wait_until(return_button, 'mobile takeover prompt again', 45)
                device('shell', 'input', 'tap', str(bounds[0][0]), str(bounds[0][1]))
                wait_until(lambda: tmux('show-option', '-t', 'test', '-qv', '@slon_device', check=False).stdout.strip() == 'mobile',
                           'mobile regains control again', 45)
                time.sleep(2)
                (desktop_root / 'enter').touch()
                wait_until(lambda: (desktop_root / 'entered').exists(), 'desktop Enter key', 20)
                wait_until(lambda: tmux('show-option', '-t', 'test', '-qv', '@slon_device', check=False).stdout.strip() == 'desktop',
                           'desktop regains control with Enter', 45)
                bounds.clear()
                wait_until(return_button, 'mobile takeover prompt after Enter', 45)
                device('shell', 'input', 'tap', str(bounds[0][0]), str(bounds[0][1]))
                wait_until(lambda: tmux('show-option', '-t', 'test', '-qv', '@slon_device', check=False).stdout.strip() == 'mobile',
                           'mobile regains control after Enter', 45)
                print('Flutter desktop and Android exchanged control in both directions.', flush=True)
            print('Desktop-to-Android control handover passed.', flush=True)
        device('shell', 'input', 'keyevent', 'HOME')
        def service_active():
            state = device('shell', 'dumpsys', 'activity', 'services', package, check=False).stdout
            return 'TerminalConnectionService' in state and 'isForeground=true' in state
        wait_until(service_active, 'background connection service', 30)
        device('shell', 'am', 'start', '-n', package + '/.MainActivity')
        screenshot = os.environ.get('SLON_ANDROID_TEST_SCREENSHOT')
        if screenshot:
            data = subprocess.run([adb, '-s', serial, 'exec-out', 'screencap', '-p'],
                                  env=env, capture_output=True, check=True, timeout=30).stdout
            Path(screenshot).write_bytes(data)
        device('shell', 'am', 'force-stop', package)
        if recovery_upgrade:
            sshd.terminate()
            sshd.wait(timeout=10)
            wait_until(lambda: port_available(ssh_port), 'isolated SSH shutdown', 10)
        device('install', '-r', str(new_apk), timeout=120)
        print('Updated release installed.', flush=True)
        before = (root / 'sshd.log').read_text().count('Accepted publickey')
        device('shell', 'am', 'start', '-n', package + '/.MainActivity')
        wait_until(lambda: (root / 'sshd.log').read_text().count('Accepted publickey') > before,
                   'automatic reconnection after update', 60)
        if recovery_upgrade:
            if not (root / 'recovered').is_file():
                raise RuntimeError('Updated app connected without verified recovery')
            print('Android: updated profile recovered SSH with its existing key.', flush=True)
        if os.environ.get('SLON_ANDROID_STRESS_FAST') == '1':
            for attempt in range(3):
                device('shell', 'am', 'force-stop', package)
                before = (root / 'sshd.log').read_text().count('Accepted publickey')
                device('shell', 'am', 'start', '-n', package + '/.MainActivity')
                wait_until(lambda: (root / 'sshd.log').read_text().count('Accepted publickey') > before,
                           f'rapid restart {attempt + 1}', 60)
        if 'SLON_EMULATOR_TEST' not in tmux('capture-pane', '-p', '-t', 'test').stdout:
            raise RuntimeError('Terminal content was lost during update')
        installed = device('shell', 'dumpsys', 'package', package).stdout
        version = re.fullmatch(r'SLON-(.+)-\d+\.apk', new_apk.name)
        if version is None or not re.search(r'(?m)^\s*versionName=' + re.escape(version.group(1)) + r'\s*$', installed):
            raise RuntimeError('Unexpected installed version')
        exits = device('shell', 'dumpsys', 'activity', 'exit-info', package).stdout
        if 'APP CRASH' in exits:
            raise RuntimeError('Android reported an application crash during the test')
        print('Android: installation, SSH connection, terminal input, signed update and reconnection passed.')
    except Exception:
        screenshot = subprocess.run([adb, '-s', serial, 'exec-out', 'screencap', '-p'],
                                    env=env, capture_output=True, timeout=15)
        if screenshot.returncode == 0 and screenshot.stdout:
            Path('/tmp/slon-android-emulator-debug.png').write_bytes(screenshot.stdout)
            print('Isolated emulator screenshot saved to /tmp/slon-android-emulator-debug.png')
        if (root / 'sshd.log').is_file():
            print('Isolated SSH server log:', (root / 'sshd.log').read_text()[-3000:])
        if (root / 'desktop.log').is_file():
            print('Isolated desktop log:', (root / 'desktop.log').read_text()[-3000:])
        if (root / 'recovery.log').is_file():
            print('Isolated recovery log:', (root / 'recovery.log').read_text()[-1000:])
        lines = (root / 'emulator.log').read_text().splitlines()
        print('Emulator log:', '\n'.join(line for line in lines if 'adb.pubkey' not in line)[-2000:])
        logs = device('logcat', '-d', '-t', '5000', check=False, timeout=15).stdout.splitlines()
        print('Application log:', '\n'.join(line for line in logs
              if package in line or 'AndroidRuntime' in line or 'flutter' in line.lower())[-4000:])
        print('Crash log:', device('logcat', '-b', 'crash', '-d', check=False, timeout=15).stdout[-4000:])
        raise
    finally:
        device('emu', 'kill', check=False, timeout=15)
        if virtual.poll() is None:
            virtual.terminate()
        try:
            virtual.wait(timeout=15)
        except subprocess.TimeoutExpired:
            virtual.kill()
            virtual.wait()
        if sshd is not None and sshd.poll() is None:
            sshd.terminate()
            sshd.wait(timeout=10)
        if relay_sshd is not None and relay_sshd.poll() is None:
            relay_sshd.terminate()
            relay_sshd.wait(timeout=10)
        if recovery is not None and recovery.poll() is None:
            recovery.terminate()
            recovery.wait(timeout=10)
        if desktop is not None and desktop.poll() is None:
            if os.environ.get('SLON_ANDROID_FULL_DESKTOP') == '1':
                (root / 'desktop/stop').touch()
                try:
                    desktop.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    desktop.terminate()
                    desktop.wait(timeout=10)
            else:
                desktop.terminate()
                desktop.wait(timeout=10)
        if desktop_log is not None:
            desktop_log.close()
        if ssh_log is not None:
            ssh_log.close()
        if relay_log is not None:
            relay_log.close()
        if recovery_log is not None:
            recovery_log.close()
        tmux('kill-server', check=False)
        log.close()
