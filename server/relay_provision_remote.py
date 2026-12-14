"""Provision the restricted SLON forwarding account on a relay host.

This script runs as root through an already authenticated SSH connection. It
keeps existing users and keys, validates the daemon configuration before reload,
and restores the previous configuration if validation or reload fails.
"""
import json
import fcntl
import base64
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import subprocess
import sys
import tempfile

BEGIN = '# BEGIN SLON RELAY'
END = '# END SLON RELAY'


def render_config(original, port):
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError('Invalid relay port')
    if original.count(BEGIN) != original.count(END) or original.count(BEGIN) > 1:
        raise ValueError('Unexpected existing SLON configuration')
    ports = {port}
    if BEGIN in original:
        existing = original[original.index(BEGIN):original.index(END)]
        matches = re.findall(r'^\s*PermitOpen\s+([^\n#]+)', existing, re.MULTILINE | re.IGNORECASE)
        if len(matches) != 1:
            raise ValueError('Unexpected existing SLON relay restrictions')
        for item in matches[0].split():
            match = re.fullmatch(r'127\.0\.0\.1:(\d{1,5})', item)
            if not match or not 1 <= int(match.group(1)) <= 65535:
                raise ValueError('Unexpected existing SLON relay port')
            ports.add(int(match.group(1)))
    permit_open = ' '.join(f'127.0.0.1:{item}' for item in sorted(ports))
    block = ('\n' + BEGIN + '\nMatch all\nMatch User slon-relay\n'
             '    AllowTcpForwarding local\n'
             f'    PermitOpen {permit_open}\n'
             '    AllowStreamLocalForwarding no\n'
             '    PermitTTY no\n    X11Forwarding no\n'
             '    PasswordAuthentication no\n    KbdInteractiveAuthentication no\n'
             '    AuthenticationMethods publickey\n'
             '    PermitTunnel no\n    PermitUserRC no\n'
             'Match all\n' + END + '\n')
    if BEGIN in original:
        start = original.index(BEGIN)
        end = original.index(END, start) + len(END)
        return original[:start].rstrip('\n') + block + original[end:].lstrip('\n')
    return original.rstrip('\n') + block


def effective_is_restricted(text, port, expected_targets=None):
    values = {}
    for line in text.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2:
            values[parts[0].lower()] = parts[1].lower()
    open_targets = values.get('permitopen', '').split()
    valid_targets = all(re.fullmatch(r'127\.0\.0\.1:(\d{1,5})', target)
                        and 1 <= int(target.rsplit(':', 1)[1]) <= 65535 for target in open_targets)
    return (values.get('allowtcpforwarding') == 'local' and
            values.get('allowstreamlocalforwarding') == 'no' and
            values.get('permittunnel') == 'no' and
            valid_targets and f'127.0.0.1:{port}' in open_targets and
            (expected_targets is None or set(open_targets) == set(expected_targets)) and
            values.get('permittty') == 'no' and
            values.get('x11forwarding') == 'no' and
            values.get('passwordauthentication') == 'no' and
            values.get('kbdinteractiveauthentication') == 'no' and
            values.get('authenticationmethods') == 'publickey' and
            values.get('permituserrc') == 'no')


def atomic_write(path, data, mode=0o600):
    if path.is_symlink():
        raise ValueError(f'Unexpected symlink {path}')
    info = path.stat() if path.exists() else None
    fd, temp = tempfile.mkstemp(prefix='.slon-', dir=path.parent)
    try:
        os.fchmod(fd, info.st_mode & 0o777 if info else mode)
        if info:
            os.fchown(fd, info.st_uid, info.st_gid)
        with os.fdopen(fd, 'w') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def run(*args):
    return subprocess.run(args, text=True, capture_output=True, check=True, timeout=30)


def install_admin_helper(user, encoded):
    if user == 'root':
        return lambda: None
    if not isinstance(user, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]{0,31}', user):
        raise ValueError('Некорректный пользователь сервера')
    pwd.getpwnam(user)
    if not isinstance(encoded, str) or len(encoded) > 16000:
        raise ValueError('Некорректный компонент управления')
    data = base64.b64decode(encoded, validate=True).decode('utf-8')
    if not data.startswith('#!/usr/bin/python3\n"""Run on the relay as its administrator'):
        raise ValueError('Некорректный компонент управления')
    helper_dir = Path('/usr/local/lib/slon')
    helper_dir.mkdir(mode=0o755, parents=True, exist_ok=True)
    for path in (helper_dir, helper_dir.parent, helper_dir.parent.parent):
        info = path.lstat()
        if path.is_symlink() or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError('Небезопасный каталог системного компонента')
    helper = helper_dir / 'relay_authorize.py'
    if helper.exists() and not helper.read_text().startswith('#!/usr/bin/python3\n"""Run on the relay as its administrator'):
        raise ValueError('Существующий компонент relay принадлежит другому приложению')
    sudoers_dir = Path('/etc/sudoers.d')
    if not sudoers_dir.is_dir() or sudoers_dir.is_symlink():
        raise ValueError('На сервере отсутствует каталог sudoers.d')
    rule = sudoers_dir / ('slon-relay-' + user)
    marker = '# Managed by SLON\n'
    contents = marker + f'{user} ALL=(root) NOPASSWD: /usr/local/lib/slon/relay_authorize.py ""\n'
    if rule.exists() and not rule.read_text().startswith(marker):
        raise ValueError('Существующее правило sudo принадлежит другому приложению')
    old_helper = helper.read_text() if helper.exists() else None
    old_rule = rule.read_text() if rule.exists() else None
    def rollback():
        for path, old in ((rule, old_rule), (helper, old_helper)):
            if old is None:
                path.unlink(missing_ok=True)
            else:
                atomic_write(path, old)
    try:
        atomic_write(helper, data, mode=0o755)
        os.chmod(helper, 0o755)
        # visudo validates the rule before it becomes active.
        fd, candidate = tempfile.mkstemp(prefix='.slon-sudo-', dir=sudoers_dir)
        try:
            with os.fdopen(fd, 'w') as stream:
                stream.write(contents)
            visudo = shutil.which('visudo') or '/usr/sbin/visudo'
            run(visudo, '-c', '-f', candidate)
        finally:
            os.unlink(candidate)
        atomic_write(rule, contents, mode=0o440)
        os.chmod(rule, 0o440)
        sudo = shutil.which('sudo')
        if not sudo:
            raise ValueError('На сервере отсутствует sudo')
        check = subprocess.run([sudo, '-n', '-l', '-U', user, str(helper)],
                               capture_output=True, timeout=15)
        if check.returncode != 0:
            raise ValueError('Правило sudo для управления relay не применяется')
    except Exception:
        rollback()
        raise
    return rollback


def apply_sshd_config(config, original, updated, port, sshd, request):
    """Validate a staged config before atomically replacing the live file."""
    fd, candidate = tempfile.mkstemp(prefix='.slon-sshd-', dir=config.parent)
    rollback_helper = lambda: None
    replaced = False
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(updated)
        run(sshd, '-t', '-f', candidate)
        result = run(sshd, '-T', '-f', candidate, '-C', 'user=slon-relay,addr=127.0.0.1,host=localhost')
        block = updated[updated.index(BEGIN):updated.index(END)]
        expected = re.search(r'^\s*PermitOpen\s+([^\n#]+)', block, re.MULTILINE | re.IGNORECASE).group(1).split()
        if not effective_is_restricted(result.stdout, port, expected):
            raise ValueError('Ограничения SSH для relay не применились')
        rollback_helper = install_admin_helper(request.get('adminUser', 'root'), request.get('helper', ''))
        if config.is_symlink() or config.read_text() != original:
            raise ValueError('SSH-конфигурация изменилась во время настройки relay')
        atomic_write(config, updated)
        replaced = True
        if not shutil.which('systemctl'):
            raise ValueError('Не найден systemctl для применения SSH-конфигурации')
        for service in ('sshd.service', 'ssh.service'):
            result = subprocess.run(['systemctl', 'reload', service], capture_output=True, timeout=30)
            if result.returncode == 0:
                break
        else:
            raise ValueError('Не удалось применить SSH-конфигурацию')
    except Exception:
        try:
            rollback_helper()
        finally:
            if replaced:
                atomic_write(config, original)
        raise
    finally:
        os.unlink(candidate)


def main():
    if os.geteuid() != 0:
        raise PermissionError('Для настройки relay требуется root или sudo без запроса пароля')
    request = json.loads(sys.stdin.buffer.readline(16385))
    port = request.get('port', 22058)
    config = Path('/etc/ssh/sshd_config')
    original = config.read_text()
    updated = render_config(original, port)
    sshd = shutil.which('sshd') or '/usr/sbin/sshd'
    useradd = shutil.which('useradd')
    try:
        account = pwd.getpwnam('slon-relay')
    except KeyError:
        if not useradd:
            raise ValueError('На сервере отсутствует useradd')
        shell = next((p for p in ('/usr/sbin/nologin', '/sbin/nologin', '/usr/bin/nologin') if Path(p).exists()), None)
        if not shell:
            raise ValueError('На сервере отсутствует nologin')
        openssl = shutil.which('openssl')
        if not openssl:
            raise ValueError('На сервере отсутствует openssl')
        # A random, discarded password hash keeps key authentication usable on
        # servers with UsePAM=no. Password login is independently disabled.
        hashed = subprocess.run([openssl, 'passwd', '-6', '-stdin'],
            input=secrets.token_urlsafe(48) + '\n', text=True, capture_output=True,
            check=True, timeout=10).stdout.strip()
        if not hashed.startswith('$6$'):
            raise ValueError('Не удалось подготовить учётную запись relay')
        run(useradd, '--system', '--user-group', '--create-home', '--home-dir', '/home/slon-relay',
            '--shell', shell, '--password', hashed, 'slon-relay')
        account = pwd.getpwnam('slon-relay')
    if account.pw_dir != '/home/slon-relay' or not account.pw_shell.endswith('/nologin'):
        raise ValueError('Существующая учётная запись slon-relay имеет неожиданные настройки')
    home = Path(account.pw_dir)
    ssh_dir = home / '.ssh'
    if home.is_symlink() or ssh_dir.is_symlink():
        raise ValueError('Недопустимый путь учётной записи relay')
    ssh_dir.mkdir(mode=0o700, exist_ok=True)
    os.chmod(ssh_dir, 0o700)
    os.chown(ssh_dir, account.pw_uid, account.pw_gid)
    keys = ssh_dir / 'authorized_keys'
    if keys.is_symlink():
        raise ValueError('Недопустимый файл ключей relay')
    fd = os.open(keys, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    os.chmod(keys, 0o600)
    os.chown(keys, account.pw_uid, account.pw_gid)
    apply_sshd_config(config, original, updated, port, sshd, request)
    print(json.dumps({'ok': True}), flush=True)


if __name__ == '__main__':
    try:
        lock_path = Path('/run/lock/slon-relay-setup.lock')
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'r+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            main()
    except subprocess.CalledProcessError:
        print(json.dumps({'error': 'Не удалось подготовить учётную запись или проверить SSH'}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
