#!/usr/bin/python3
"""Install one fixed-purpose, unprivileged SLON tunnel system service."""
import json
import fcntl
import os
from pathlib import Path
import pwd
import re
import subprocess
import sys
import tempfile

MARKER = '# Managed by SLON relay\n'


def quote(value):
    if any(c in value for c in ('\n', '\r', '\x00')):
        raise ValueError('Некорректный путь к службе')
    return '"' + value.replace('%', '%%').replace('\\', '\\\\').replace('"', '\\"') + '"'


def atomic_write(path, data, mode):
    if path.is_symlink():
        raise ValueError('Недопустимый путь системной службы')
    fd, temporary = tempfile.mkstemp(prefix='.slon-', dir=path.parent)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def encrypt_password(password, *, runner=subprocess.run):
    arguments = ['/usr/bin/systemd-creds', 'encrypt', '--name=slon-relay-password']
    try:
        result = runner(arguments + ['-', '-'], input=password.encode('utf-8'),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=30)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        # Some systems expose a TPM device that cannot actually be used.
        # The host-bound systemd key is still protected by root-only access.
        result = runner(arguments + ['--with-key=host', '-', '-'], input=password.encode('utf-8'),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=30)
    return result.stdout


def service_text(account, relay_id, profile, runtime, credential, *, standby=True):
    name = account.pw_name
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', name):
        raise ValueError('Некорректный пользователь службы')
    text = (MARKER + '[Unit]\nDescription=SLON relay SSH tunnel\n'
            'After=network-online.target slon-lan-ssh.service\n'
            'Wants=network-online.target slon-lan-ssh.service\n\n'
            '[Service]\nType=simple\n' + f'User={name}\n' +
            f'Environment={quote("HOME=" + account.pw_dir)}\n' +
            f'Environment={quote("SLON_RELAY_CONFIG=" + str(profile))}\n')
    if standby:
        text += 'Environment="SLON_RELAY_STANDBY=1"\n'
    if credential:
        text += f'LoadCredentialEncrypted={quote("slon-relay-password:" + str(credential))}\n'
    text += (f'ExecStart={quote("/usr/bin/python3")} {quote(str(runtime / "network/tunnel.py"))}\n'
             'Restart=always\nRestartSec=5\n\n[Install]\nWantedBy=multi-user.target\n')
    return text


def set_retired(unit, unit_name, retired, *, runner=subprocess.run):
    """Change boot/restart policy without stopping an established tunnel."""
    if unit.is_symlink() or not unit.is_file():
        raise ValueError('Служба relay не найдена')
    old = unit.read_text()
    if not old.startswith(MARKER):
        raise ValueError('Служба не принадлежит SLON')
    before, after = ('always', 'no') if retired else ('no', 'always')
    already = old.count('Restart=' + after + '\n') == 1 and not old.count('Restart=' + before + '\n')
    if not already and (old.count('Restart=' + before + '\n') != 1 or old.count('Restart=' + after + '\n')):
        raise ValueError('Неожиданные настройки перезапуска relay')
    was_enabled = runner(['/usr/bin/systemctl', 'is-enabled', '--quiet', unit_name],
                         capture_output=True, timeout=15).returncode == 0
    updated = old if already else old.replace('Restart=' + before + '\n', 'Restart=' + after + '\n', 1)
    try:
        atomic_write(unit, updated.encode(), 0o644)
        runner(['/usr/bin/systemctl', 'daemon-reload'], capture_output=True, check=True, timeout=15)
        runner(['/usr/bin/systemctl', 'disable' if retired else 'enable', unit_name],
               capture_output=True, check=True, timeout=30)
    except Exception:
        atomic_write(unit, old.encode(), 0o644)
        runner(['/usr/bin/systemctl', 'daemon-reload'], capture_output=True, timeout=15)
        runner(['/usr/bin/systemctl', 'enable' if was_enabled else 'disable', unit_name],
               capture_output=True, timeout=30)
        raise


def main():
    if os.geteuid() != 0:
        raise PermissionError('Требуется системное разрешение')
    uid = int(os.environ.get('PKEXEC_UID', '-1'))
    if uid <= 0:
        raise PermissionError('Не определён пользователь приложения')
    account = pwd.getpwuid(uid)
    request = json.loads(sys.stdin.buffer.readline(16385))
    if not isinstance(request, dict):
        raise ValueError('Некорректный запрос')
    relay_id, action = request['id'], request['action']
    if not isinstance(relay_id, str) or not re.fullmatch(r'[a-f0-9]{20}', relay_id):
        raise ValueError('Некорректный идентификатор сервера')
    unit_name = f'slon-relay-{uid}-{relay_id}.service'
    unit = Path('/etc/systemd/system') / unit_name
    credential = Path('/etc/credstore.encrypted') / f'slon-relay-{uid}-{relay_id}.cred'
    credential.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    for directory in (unit.parent, unit.parent.parent, credential.parent):
        info = directory.lstat()
        if directory.is_symlink() or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError('Небезопасный системный каталог')
    if unit.is_symlink() or (unit.exists() and not unit.read_text().startswith(MARKER)):
        raise ValueError('Существующая служба не принадлежит SLON')
    if action in ('retire', 'unretire'):
        set_retired(unit, unit_name, action == 'retire')
        print(json.dumps({'ok': True}), flush=True)
        return
    if action == 'remove':
        if unit.exists():
            subprocess.run(['/usr/bin/systemctl', 'disable', '--now', unit_name], capture_output=True, check=True, timeout=30)
            unit.unlink()
            credential.unlink(missing_ok=True)
            subprocess.run(['/usr/bin/systemctl', 'daemon-reload'], capture_output=True, check=True, timeout=15)
        print(json.dumps({'ok': True}), flush=True)
        return
    if action != 'install':
        raise ValueError('Некорректная операция')
    home = Path(account.pw_dir)
    profile = home / '.config/slon/relays' / (relay_id + '.json')
    runtime = home / '.local/opt/slon-flutter/runtime'
    if profile.is_symlink() or not profile.is_file() or profile.stat().st_uid != uid:
        raise ValueError('Конфигурация сервера недоступна')
    if not (runtime / 'network/tunnel.py').is_file():
        raise ValueError('Компонент туннеля не установлен')
    profile_data = json.loads(profile.read_text())
    secret_id = profile_data.get('secretId', '')
    password = request.get('password', '')
    if not isinstance(password, str) or '\x00' in password or '\n' in password or '\r' in password:
        raise ValueError('Некорректный пароль')
    if bool(secret_id) != bool(password):
        raise ValueError('Пароль сервера недоступен')
    use_credential = credential if password else None
    content = service_text(account, relay_id, profile, runtime, use_credential)
    existing = unit.exists()
    if existing:
        legacy = service_text(account, relay_id, profile, runtime, use_credential, standby=False)
        if unit.read_text() not in (content, legacy) or (password and (credential.is_symlink() or not credential.is_file())):
            raise ValueError('Системная служба этого сервера уже отличается')
        print(json.dumps({'ok': True, 'unit': unit_name, 'created': False}), flush=True)
        return
    if credential.exists() or credential.is_symlink():
        raise ValueError('Учётные данные службы уже существуют')
    try:
        if password:
            atomic_write(credential, encrypt_password(password), 0o600)
        atomic_write(unit, content.encode(), 0o644)
        subprocess.run(['/usr/bin/systemctl', 'daemon-reload'], capture_output=True, check=True, timeout=15)
        subprocess.run(['/usr/bin/systemctl', 'enable', '--now', unit_name], capture_output=True, check=True, timeout=30)
        subprocess.run(['/usr/bin/systemctl', 'is-active', '--quiet', unit_name], capture_output=True, check=True, timeout=10)
    except Exception:
        subprocess.run(['/usr/bin/systemctl', 'disable', '--now', unit_name], capture_output=True, timeout=20)
        unit.unlink(missing_ok=True)
        credential.unlink(missing_ok=True)
        subprocess.run(['/usr/bin/systemctl', 'daemon-reload'], capture_output=True, timeout=15)
        raise
    print(json.dumps({'ok': True, 'unit': unit_name, 'created': True}), flush=True)


if __name__ == '__main__':
    try:
        lock_path = Path('/run/lock/slon-relay-service.lock')
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'r+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print(json.dumps({'error': 'Не удалось настроить системную службу relay'}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
