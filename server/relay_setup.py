"""Prepare and verify a chosen SSH relay without changing the active route."""
import hashlib
import base64
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile

try:
    from . import relay_config
    from .devices import parse_key
except ImportError:
    import relay_config
    from devices import parse_key


def valid_host(host):
    if not isinstance(host, str) or not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}', host))


def scan(host, port):
    if not valid_host(host):
        raise ValueError('Некорректный адрес сервера')
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError('Некорректный SSH-порт')
    result = subprocess.run(['/usr/bin/ssh-keyscan', '-T', '5', '-p', str(port), '-t', 'ed25519', host],
                            capture_output=True, text=True, timeout=8, check=True)
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[1] == 'ssh-ed25519':
            key, fingerprint = parse_key(' '.join(fields[1:3]))
            return {'host': host, 'port': port, 'key': key, 'fingerprint': fingerprint}
    raise ValueError('Сервер не предоставил ключ Ed25519')


def candidate(host, port, user, identity, scanned, expected_fingerprint, *, remote_port=22058, state_dir=None):
    if not isinstance(user, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]{0,31}', user):
        raise ValueError('Некорректный пользователь сервера')
    key, fingerprint = parse_key(scanned)
    if fingerprint != expected_fingerprint:
        raise ValueError('Отпечаток ключа сервера не совпадает')
    if not valid_host(host):
        raise ValueError('Некорректный адрес сервера')
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError('Некорректный SSH-порт')
    if identity and not Path(identity).expanduser().is_file():
        raise ValueError('SSH-ключ не найден')
    root = Path(state_dir or Path.home() / '.config/slon/relays')
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    relay_id = hashlib.sha256(f'{user}@{host}:{port}:{remote_port}:{fingerprint}'.encode()).hexdigest()[:20]
    known_hosts = root / (relay_id + '.known_hosts')
    host_label = host if port == 22 else f'[{host}]:{port}'
    fd, temp = tempfile.mkstemp(prefix='.known-hosts-', dir=root)
    try:
        with open(fd, 'w') as stream:
            stream.write(host_label + ' ' + key + '\n')
        Path(temp).replace(known_hosts)
    finally:
        Path(temp).unlink(missing_ok=True)
    config = relay_config.validate({'version': 1, 'target': f'{user}@{host}', 'port': port,
        'identity': identity, 'knownHosts': str(known_hosts), 'fingerprint': fingerprint,
        'jump': '', 'remotePort': remote_port, 'serviceId': relay_id})
    return relay_id, config


def provision(config, *, sudo_password=''):
    config = relay_config.validate(config)
    if not isinstance(sudo_password, str):
        raise ValueError('Некорректный пароль sudo')
    script = Path(__file__).with_name('relay_provision_remote.py').read_text()
    # Root can execute directly. Other accounts need passwordless sudo on this host.
    bootstrap = '''set -eu
if ! command -v python3 >/dev/null 2>&1 || ! command -v openssl >/dev/null 2>&1 ||
   ! command -v useradd >/dev/null 2>&1 || ! { command -v sshd >/dev/null 2>&1 || test -x /usr/sbin/sshd; }; then
  if command -v apt-get >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq >&2
    apt-get install -y python3 openssl openssh-server passwd >&2
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y python3 openssl openssh-server shadow-utils >&2
  elif command -v pacman >/dev/null 2>&1; then
    pacman -Sy --noconfirm python openssl openssh shadow >&2
  else
    echo 'SLON: пакетный менеджер сервера не поддерживается' >&2
    exit 1
  fi
fi
exec python3 -c ''' + shlex.quote(script)
    remote = 'sh -c ' + shlex.quote(bootstrap)
    admin_user = config['target'].split('@', 1)[0] if '@' in config['target'] else 'root'
    helper = Path(__file__).with_name('relay_authorize.py').read_bytes()
    payload = json.dumps({'port': config['remotePort'], 'adminUser': admin_user,
        'helper': base64.b64encode(helper).decode()}) + '\n'
    if not config['target'].startswith('root@'):
        check = subprocess.run(relay_config.options(config, jump='') + [config['target'], 'sudo -n true'],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=15, env=relay_config.ssh_env(config))
        if check.returncode == 0:
            remote = 'sudo -n ' + remote
        elif sudo_password or config['secretId']:
            try:
                from .relay_secret import read
            except ImportError:
                from relay_secret import read
            remote = "sudo -S -p '' " + remote
            password = sudo_password or read(config['secretId'])
            if '\n' in password or '\r' in password or '\x00' in password:
                raise ValueError('Некорректный пароль sudo')
            payload = password + '\n' + payload
        else:
            raise ValueError('Нужны root или разрешение sudo на сервере')
    result = subprocess.run(relay_config.options(config, jump='') + [config['target'], remote],
        input=payload, text=True, capture_output=True, timeout=600, check=True,
        env=relay_config.ssh_env(config))
    if json.loads(result.stdout).get('ok') is not True:
        raise ValueError('Сервер не подтвердил настройку')


def verify_tunnel(config):
    """Check a temporary reverse tunnel and the laptop's pinned host key."""
    import time
    config = relay_config.validate(config)
    opts = relay_config.options(config, jump='')
    port = config['remotePort']
    process = subprocess.Popen(opts + ['-NT', '-o', 'ExitOnForwardFailure=yes',
        '-R', f'127.0.0.1:{port}:127.0.0.1:2222', config['target']],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True,
        env=relay_config.ssh_env(config))
    try:
        public = (Path.home() / '.ssh/slon/ssh_host_ed25519_key.pub').read_text().split()[:2]
        if len(public) != 2:
            raise ValueError('Ключ ноутбука недоступен')
        for _ in range(8):
            if process.poll() is not None:
                raise ValueError('Не удалось создать обратный туннель. Проверьте порт сервера.')
            time.sleep(.5)
            result = subprocess.run(opts + [config['target'],
                f'ssh-keyscan -T 2 -t ed25519 -p {port} 127.0.0.1 2>/dev/null'],
                capture_output=True, text=True, timeout=7, env=relay_config.ssh_env(config))
            if result.returncode == 0 and any(line.split()[1:3] == public
                    for line in result.stdout.splitlines() if not line.startswith('#')):
                return
        raise ValueError('Туннель не отвечает ключом этого компьютера')
    finally:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
        if process.stderr:
            process.stderr.close()


def probe_running_tunnel(config):
    """Only reuse a listener if it presents this laptop's pinned host key."""
    config = relay_config.validate(config)
    public = (Path.home() / '.ssh/slon/ssh_host_ed25519_key.pub').read_text().split()[:2]
    if len(public) != 2:
        raise ValueError('Ключ ноутбука недоступен')
    result = subprocess.run(relay_config.options(config, jump='') + [config['target'],
        f"ssh-keyscan -T 2 -t ed25519 -p {config['remotePort']} 127.0.0.1 2>/dev/null"],
        capture_output=True, text=True, timeout=7, env=relay_config.ssh_env(config))
    return result.returncode == 0 and any(line.split()[1:3] == public
        for line in result.stdout.splitlines() if not line.startswith('#'))


def check_running_tunnel(config):
    import time
    for _ in range(10):
        if probe_running_tunnel(config):
            return
        time.sleep(1)
    raise ValueError('Служба не открыла проверенный туннель к компьютеру')


def verify_phone_route(config):
    """Prove a temporary phone key can traverse the proposed relay end to end."""
    import socket
    import time
    import uuid
    try:
        from . import relay_manager
        from .relay_cleanup import PendingRelayRemovals
    except ImportError:
        import relay_manager
        from relay_cleanup import PendingRelayRemovals
    config = relay_config.validate(config)
    opts = relay_config.options(config, jump='')
    remote_port = config['remotePort']
    device_id = uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix='slon-relay-probe-') as directory:
        private = Path(directory) / 'phone'
        subprocess.run(['/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(private)],
                       capture_output=True, check=True, timeout=10)
        public_key = ' '.join(private.with_suffix('.pub').read_text().split()[:2])
        pending = PendingRelayRemovals()
        lockfd = pending.session_lock()
        tunnel = phone = None
        try:
            pending.add(device_id, config, purpose='probe')
            relay_manager.change_key('add', device_id, public_key, relay=config, resolve_credentials=False)
            if not probe_running_tunnel(config):
                tunnel = subprocess.Popen(opts + ['-NT', '-o', 'ExitOnForwardFailure=yes',
                    '-R', f'127.0.0.1:{remote_port}:127.0.0.1:2222', config['target']],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    env=relay_config.ssh_env(config))
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                local_port = sock.getsockname()[1]
            route = relay_manager.route(relay=config)
            host, port = route['jumpHost'], route['jumpPort']
            known_hosts = config['knownHosts']
            if not known_hosts:
                # Legacy SSH aliases use the user's SSH configuration. Resolve
                # them first, then pin the actual relay key for the phone probe.
                scanned = scan(host, port)
                if scanned['fingerprint'] != route['jumpFingerprint']:
                    raise ValueError('Отпечаток ключа сервера не совпадает')
                known_hosts = str(Path(directory) / 'known_hosts')
                label = host if port == 22 else f'[{host}]:{port}'
                Path(known_hosts).write_text(f"{label} {scanned['key']}\n")
            phone_options = ['/usr/bin/ssh', '-F', '/dev/null', '-i', str(private), '-p', str(port),
                '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=yes',
                '-o', f'UserKnownHostsFile={known_hosts}', '-o', 'GlobalKnownHostsFile=/dev/null',
                '-o', 'ExitOnForwardFailure=yes', '-o', 'ConnectTimeout=5']
            phone = subprocess.Popen(phone_options + ['-NT', '-L', f'127.0.0.1:{local_port}:127.0.0.1:{remote_port}',
                'slon-relay@' + host], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            public = (Path.home() / '.ssh/slon/ssh_host_ed25519_key.pub').read_text().split()[:2]
            for _ in range(10):
                if (tunnel is not None and tunnel.poll() is not None) or phone.poll() is not None:
                    raise ValueError('Не удалось создать туннель телефона через сервер')
                time.sleep(.5)
                result = subprocess.run(['/usr/bin/ssh-keyscan', '-T', '2', '-t', 'ed25519', '-p', str(local_port), '127.0.0.1'],
                                        capture_output=True, text=True, timeout=5)
                if result.returncode == 0 and any(line.split()[1:3] == public
                        for line in result.stdout.splitlines() if not line.startswith('#')):
                    return
            raise ValueError('Телефон не получил ключ SSH этого компьютера через сервер')
        finally:
            for process in (phone, tunnel):
                if process is not None and process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=3)
            try:
                relay_manager.change_key('remove', device_id, relay=config, resolve_credentials=False)
                pending.remove(device_id, config)
            except (OSError, ValueError, subprocess.SubprocessError):
                # Retry removal on the original relay after reconnection.
                pass
            finally:
                os.close(lockfd)


def _atomic_json(path, value):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.relay-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, ensure_ascii=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        _sync_directory(path.parent)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _remove_durable(path):
    try:
        path.unlink()
    except FileNotFoundError:
        return
    _sync_directory(path.parent)


def _unit_quote(value):
    if '\n' in value or '\r' in value or '\x00' in value:
        raise ValueError('Некорректный путь к службе')
    return '"' + value.replace('%', '%%').replace('\\', '\\\\').replace('"', '\\"') + '"'


def install_tunnel(relay_id, config, runtime, *, home=None, runner=subprocess.run,
                   verify=check_running_tunnel):
    """Install an additional user service, retaining all older relay tunnels."""
    if not re.fullmatch(r'[a-f0-9]{20}', relay_id):
        raise ValueError('Некорректный идентификатор сервера')
    config = relay_config.validate(config)
    home = Path(home or Path.home())
    runtime = Path(runtime)
    tunnel = runtime / 'network/tunnel.py'
    if not tunnel.is_file():
        raise ValueError('Компонент туннеля не установлен')
    relay_dir = home / '.config/slon/relays'
    relay_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    profile_path = relay_dir / (relay_id + '.json')
    units = home / '.config/systemd/user'
    units.mkdir(parents=True, exist_ok=True)
    unit_name = f'slon-relay-{relay_id}.service'
    unit = units / unit_name
    marker = '# Managed by SLON\n'
    content = (marker + '[Unit]\nDescription=SLON relay SSH tunnel\nAfter=network-online.target\n'
        'Wants=network-online.target\n\n[Service]\nType=simple\n'
        f'Environment={_unit_quote("SLON_RELAY_CONFIG=" + str(profile_path))}\n'
        f'ExecStart={_unit_quote("/usr/bin/python3")} {_unit_quote(str(tunnel))}\n'
        'Restart=always\nRestartSec=5\n\n[Install]\nWantedBy=default.target\n')
    if unit.exists() and unit.read_text() != content:
        raise ValueError('Служба с этим именем уже существует')
    if profile_path.exists():
        old_profile = relay_config.validate(json.loads(profile_path.read_text()))
        if not old_profile['serviceId'] and config['serviceId'] == relay_id:
            old_profile['serviceId'] = relay_id
        if old_profile != config:
            raise ValueError('Конфигурация этого сервера уже отличается')
    existing = unit.exists()
    if not existing:
        _atomic_json(profile_path, config)
        unit.write_text(content)
    try:
        runner(['/usr/bin/systemctl', '--user', 'daemon-reload'], capture_output=True, check=True, timeout=15)
        runner(['/usr/bin/systemctl', '--user', 'enable', '--now', unit_name], capture_output=True, check=True, timeout=30)
        runner(['/usr/bin/systemctl', '--user', 'is-active', '--quiet', unit_name], capture_output=True, check=True, timeout=10)
        verify(config)
    except Exception:
        if not existing:
            runner(['/usr/bin/systemctl', '--user', 'disable', '--now', unit_name], capture_output=True, check=False, timeout=20)
            unit.unlink(missing_ok=True)
            profile_path.unlink(missing_ok=True)
            runner(['/usr/bin/systemctl', '--user', 'daemon-reload'], capture_output=True, check=False, timeout=15)
        raise
    return unit_name


def activate(config, *, path=None):
    """Switch new phone invitations only after setup and tunnel verification."""
    _atomic_json(Path(path or relay_config.CONFIG), relay_config.validate(config))


def system_service_request(action, relay_id, password=''):
    request = json.dumps({'action': action, 'id': relay_id, 'password': password}) + '\n'
    try:
        result = subprocess.run(['/usr/bin/pkexec', '/usr/local/lib/slon/relay_service_admin.py'],
            input=request, text=True, capture_output=True, timeout=120, check=True)
    except subprocess.CalledProcessError as error:
        raise ValueError('Не удалось получить системное разрешение или запустить службу') from error
    response = json.loads(result.stdout)
    if response.get('ok') is not True:
        raise ValueError('Не удалось настроить системную службу relay')
    return response


class RelayRollbackError(ValueError):
    """The new service could not be removed, so its inputs must be retained."""


def install_system_tunnel(relay_id, config, runtime, *, home=None,
                          request=system_service_request, verify=check_running_tunnel,
                          activate_config=None):
    """Install a system service with a systemd-encrypted SSH credential."""
    if not re.fullmatch(r'[a-f0-9]{20}', relay_id):
        raise ValueError('Некорректный идентификатор сервера')
    config = relay_config.validate(config)
    home = Path(home or Path.home())
    if not (Path(runtime) / 'network/tunnel.py').is_file():
        raise ValueError('Компонент туннеля не установлен')
    profile_path = home / '.config/slon/relays' / (relay_id + '.json')
    if profile_path.exists():
        old_profile = relay_config.validate(json.loads(profile_path.read_text()))
        if not old_profile['serviceId'] and config['serviceId'] == relay_id:
            old_profile['serviceId'] = relay_id
        if old_profile != config:
            raise ValueError('Конфигурация этого сервера уже отличается')
    profile_existed = profile_path.exists()
    if not profile_existed:
        _atomic_json(profile_path, config)
    keep_profile = False
    try:
        if config['secretId']:
            try:
                from .relay_secret import read
            except ImportError:
                from relay_secret import read
            password = read(config['secretId'])
        else:
            password = ''
        response = request('install', relay_id, password)
        try:
            verify(config)
            if activate_config is not None:
                activate_config(config)
        except Exception:
            if response.get('created'):
                try:
                    request('remove', relay_id)
                except Exception as cleanup_error:
                    # The service might still be running. Do not remove its
                    # profile or secret, and make the incomplete rollback clear.
                    keep_profile = True
                    raise RelayRollbackError(
                        'Не удалось завершить настройку и удалить новую службу relay; '
                        'её конфигурация сохранена для восстановления'
                    ) from cleanup_error
            raise
    except Exception:
        if not profile_existed and not keep_profile:
            profile_path.unlink(missing_ok=True)
        raise
    return response['unit']


def active_service_id(base_id, *, home=None):
    if not isinstance(base_id, str) or not re.fullmatch(r'[a-f0-9]{20}', base_id):
        raise ValueError('Некорректный идентификатор службы relay')
    pointer = Path(home or Path.home()) / '.config/slon/relays' / (base_id + '.active.json')
    if not pointer.exists():
        return base_id
    value = json.loads(pointer.read_text()).get('serviceId')
    if not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{20}', value):
        raise ValueError('Некорректная запись службы relay')
    return value


def rotate_system_tunnel(base_id, old_id, new_id, config, runtime, *, home=None,
                         request=system_service_request, install=install_system_tunnel,
                         activate_config=activate):
    """Prepare a standby tunnel and retire the old service without stopping it."""
    for value in (base_id, old_id, new_id):
        if not re.fullmatch(r'[a-f0-9]{20}', value):
            raise ValueError('Некорректный идентификатор службы relay')
    if new_id == old_id:
        raise ValueError('Новая служба должна иметь отдельный идентификатор')
    root = Path(home or Path.home()) / '.config/slon/relays'
    pointer, journal = root / (base_id + '.active.json'), root / (base_id + '.rotation.json')
    active_path = root.parent / 'relay.json'
    if journal.exists():
        raise ValueError('Предыдущее обновление relay требует восстановления')
    unit_path = Path('/etc/systemd/system') / f'slon-relay-{os.getuid()}-{new_id}.service'
    if (root / (new_id + '.json')).exists() or unit_path.exists():
        raise ValueError('Идентификатор новой службы relay уже занят')
    before = pointer.read_bytes() if pointer.exists() else None
    active_before = active_path.read_bytes() if active_path.exists() else None
    _atomic_json(journal, {'oldId': old_id, 'newId': new_id, 'config': relay_config.validate(config),
                           'previousPointer': json.loads(before) if before else None,
                           'previousActive': json.loads(active_before) if active_before else None})
    created = retired = False
    try:
        created = True
        unit = install(new_id, config, runtime, home=home, request=request)
        retired = True
        request('retire', old_id)
        _atomic_json(pointer, {'serviceId': new_id})
        activate_config(config)
        _remove_durable(journal)
        return unit
    except Exception as error:
        try:
            if retired:
                request('unretire', old_id)
            if created:
                request('remove', new_id)
                _remove_durable(root / (new_id + '.json'))
            if before is None:
                _remove_durable(pointer)
            else:
                _atomic_json(pointer, json.loads(before))
            if active_before is None:
                _remove_durable(active_path)
            else:
                _atomic_json(active_path, json.loads(active_before))
            _remove_durable(journal)
        except Exception as cleanup_error:
            # Keep the new service and its credentials available for recovery.
            raise RelayRollbackError('Не удалось завершить восстановление relay; настройки сохранены') from cleanup_error
        raise error


def recover_rotation(base_id, *, home=None, request=system_service_request,
                     verify=check_running_tunnel, activate_config=activate, runner=subprocess.run):
    """Finish or roll back an interrupted relay credential update."""
    if not re.fullmatch(r'[a-f0-9]{20}', base_id):
        raise ValueError('Некорректный идентификатор службы relay')
    root = Path(home or Path.home()) / '.config/slon/relays'
    journal, pointer = root / (base_id + '.rotation.json'), root / (base_id + '.active.json')
    if not journal.exists():
        return False
    entry = json.loads(journal.read_text())
    old_id, new_id = entry['oldId'], entry['newId']
    if any(not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{20}', value)
           for value in (old_id, new_id)) or old_id == new_id:
        raise ValueError('Некорректная запись восстановления relay')
    config = relay_config.validate(entry['config'])
    if config['serviceId'] != new_id:
        raise ValueError('Некорректная конфигурация восстановления relay')
    unit = f'slon-relay-{os.getuid()}-{new_id}.service'
    status = runner(['/usr/bin/systemctl', 'is-enabled', unit],
                    capture_output=True, text=True, timeout=15)
    state = status.stdout.strip()
    if status.returncode == 0 and state in ('enabled', 'enabled-runtime'):
        # If networking is temporarily unavailable, keep both services and
        # the journal intact for a later retry instead of discarding access.
        verify(config)
        request('retire', old_id)
        _atomic_json(pointer, {'serviceId': new_id})
        activate_config(config)
    elif (status.returncode == 1 and state == 'disabled') or (status.returncode == 4 and state == 'not-found'):
        request('unretire', old_id)
        request('remove', new_id)
        _remove_durable(root / (new_id + '.json'))
        previous = entry.get('previousPointer')
        if previous is None:
            _remove_durable(pointer)
        else:
            _atomic_json(pointer, previous)
        previous_active = entry.get('previousActive')
        if previous_active is None:
            _remove_durable(root.parent / 'relay.json')
        else:
            _atomic_json(root.parent / 'relay.json', previous_active)
    else:
        # A D-Bus failure, masked unit or unexpected state is not evidence
        # that the standby service is absent. Leave both services untouched.
        raise ValueError('Не удалось определить состояние новой службы relay')
    _remove_durable(journal)
    return True
