#!/usr/bin/env python3
"""Restore laptop networking from this checkout and the user's saved .ssh."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

from address_setup import bootstrap_address_recovery, recover_address_setup, recovery_interface

HERE = Path(__file__).resolve().parent


def phone_keys(text):
    """Extract only keys explicitly authorized for the SLON forced command."""
    keys = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        fields = shlex.split(line)
        if not fields or not re.search(r'(?:^|,)command=[^,]*server/slon\.py(?:,|$)', fields[0]):
            continue
        for i, field in enumerate(fields[:-1]):
            if field == 'ssh-ed25519':
                # The dedicated sshd enforces the command and restrictions itself.
                keys.append(f'{field} {fields[i + 1]} slon-phone\n')
                break
    if not keys:
        raise ValueError('No SLON phone key found in ~/.ssh/authorized_keys')
    return ''.join(dict.fromkeys(keys))


def merge_phone_keys(existing, imported):
    """Keep existing endpoint authorizations when restoring legacy keys."""
    lines = existing.splitlines()
    identities = set()
    for line in lines:
        try:
            fields = shlex.split(line, comments=True)
        except ValueError:
            continue
        for index, field in enumerate(fields[:-1]):
            if field == 'ssh-ed25519':
                identities.add((field, fields[index + 1]))
                break
    for line in imported.splitlines():
        fields = line.split()
        if len(fields) >= 2 and (fields[0], fields[1]) not in identities:
            lines.append(line)
            identities.add((fields[0], fields[1]))
    return '\n'.join(lines) + ('\n' if lines else '')


def render(user, home, repo, *, legacy=True):
    # Keep generated sshd/systemd commands unambiguous.
    for value in (user, str(home), str(repo)):
        if not re.fullmatch(r'[A-Za-z0-9_./-]+', value):
            raise ValueError('User and installation paths must use simple ASCII names without spaces')
    installed = Path(home) / '.local/opt/slon-flutter/runtime/server/slon.py'
    server = installed if installed.is_file() else Path(repo) / 'server/slon.py'
    variables = dict(user=user, home=home, repo=repo, server=server)
    configs = {
        '/etc/ssh/sshd_config_slon': (HERE / 'sshd_config.in').read_text().format(**variables),
        '/etc/ssh/slon-lan.nft': (HERE / 'slon-lan.nft').read_text(),
        '/etc/systemd/system/slon-lan-ssh.service': (HERE / 'slon-lan-ssh.service').read_text(),
    }
    if legacy:
        configs['/etc/systemd/system/caravan-reverse-ssh.service'] = (
            HERE / 'caravan-reverse-ssh.service.in').read_text().format(**variables)
    return configs


def render_fresh_endpoint(user, home, repo):
    """Prepare a new endpoint with no pre-authorized phone or legacy relay."""
    configs = render(user, home, repo, legacy=False)
    sshd_path = '/etc/ssh/sshd_config_slon'
    firewall_path = '/etc/ssh/slon-lan.nft'
    configs[sshd_path], count = re.subn(
        r'^AllowUsers[^\n]*$', f'AllowUsers {user}@127.0.0.1',
        configs[sshd_path], count=1, flags=re.MULTILINE)
    if count != 1:
        raise ValueError('Unexpected SLON SSH template')
    configs[firewall_path], count = re.subn(
        r'(tcp\s+dport\s+2222\s+ip\s+saddr\s*!=\s*\{)[^}]*\}',
        r'\g<1> 127.0.0.1 }', configs[firewall_path], count=1)
    if count != 1:
        raise ValueError('Unexpected SLON firewall template')
    return configs


def user_host_key(user, home):
    """Create or reuse the user's SLON host key without root writing in HOME."""
    program = '''
from pathlib import Path
import os, subprocess, sys
directory = Path(sys.argv[1]) / '.ssh/slon'
directory.mkdir(parents=True, mode=0o700, exist_ok=True)
directory.chmod(0o700)
key = directory / 'ssh_host_ed25519_key'
if not key.exists():
    subprocess.run(['/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True)
key.chmod(0o600)
public = subprocess.check_output(['/usr/bin/ssh-keygen', '-y', '-f', str(key)])
key.with_suffix('.pub').write_bytes(public)
os.chmod(key.with_suffix('.pub'), 0o644)
sys.stdout.buffer.write(key.read_bytes())
'''
    result = subprocess.run(['/usr/bin/runuser', '-u', user, '--', '/usr/bin/python3', '-c', program, str(home)],
                            capture_output=True, check=True, timeout=30)
    if not result.stdout.startswith(b'-----BEGIN OPENSSH PRIVATE KEY-----\n') or len(result.stdout) > 16384:
        raise ValueError('Invalid SLON host key')
    return result.stdout


def bootstrap_fresh_endpoint(user, home, repo, *, system_root=Path('/'),
                             runner=subprocess.run, key_loader=user_host_key, owner_uid=0):
    """Install a first local endpoint; refuse partial or foreign installations."""
    root = Path(system_root)
    def path(name):
        return root / name.lstrip('/')
    configs = render_fresh_endpoint(user, home, repo)
    sshd, firewall = path('/etc/ssh/sshd_config_slon'), path('/etc/ssh/slon-lan.nft')
    keys, host = path('/etc/ssh/slon_phone_authorized_keys'), path('/etc/ssh/slon_host_ed25519_key')
    unit = path('/etc/systemd/system/slon-lan-ssh.service')
    targets = [sshd, firewall, keys, host, unit]
    if any(item.exists() or item.is_symlink() for item in targets):
        raise ValueError('Existing or partial SLON endpoint requires manual recovery')
    for parent in (sshd.parent, unit.parent):
        info = parent.stat()
        if parent.is_symlink() or not parent.is_dir() or info.st_uid != owner_uid or info.st_mode & 0o022:
            raise ValueError('Unsafe system directory for SLON endpoint')
    service = runner(['/usr/bin/systemctl', 'is-active', '--quiet', 'slon-lan-ssh.service'],
                     capture_output=True, timeout=15)
    if service.returncode == 0:
        raise ValueError('A SLON SSH service is already running')
    if service.returncode not in (3, 4):
        raise ValueError('Cannot determine SLON SSH service state')
    load = runner(['/usr/bin/systemctl', 'show', 'slon-lan-ssh.service', '--property=LoadState', '--value'],
                  capture_output=True, check=True, timeout=15)
    if load.stdout.strip() != b'not-found':
        raise ValueError('A SLON SSH service definition already exists')
    tables = runner(['/usr/bin/nft', '-j', 'list', 'tables'],
                    capture_output=True, check=True, timeout=15)
    table_data = json.loads(tables.stdout)
    if not isinstance(table_data, dict) or not isinstance(table_data.get('nftables'), list):
        raise ValueError('Cannot determine SLON firewall state')
    if any(item.get('table', {}).get('family') == 'inet' and
           item.get('table', {}).get('name') == 'slon_lan'
           for item in table_data['nftables'] if isinstance(item, dict)):
        raise ValueError('A SLON firewall table already exists')
    # Ubuntu socket activation may not have started ssh.service yet.
    if root == Path("/") and Path("/usr/sbin/sshd").exists():
        Path("/run/sshd").mkdir(mode=0o755, exist_ok=True)
    private = key_loader(user, home)
    if not isinstance(private, bytes) or not private.startswith(b'-----BEGIN OPENSSH PRIVATE KEY-----\n'):
        raise ValueError('Invalid SLON host key')
    created = []
    enable_attempted = False
    with tempfile.TemporaryDirectory(prefix='.slon-bootstrap-', dir=sshd.parent) as directory:
        stage = Path(directory)
        staged_host = stage / 'host'
        staged_host.write_bytes(private)
        staged_host.chmod(0o600)
        candidate = stage / 'sshd_config'
        candidate.write_text(configs['/etc/ssh/sshd_config_slon'].replace(
            '/etc/ssh/slon_host_ed25519_key', str(staged_host)))
        candidate_unit = stage / 'slon-lan-ssh.service'
        candidate_unit.write_text(configs['/etc/systemd/system/slon-lan-ssh.service'])
        runner(['/usr/bin/sshd', '-t', '-f', str(candidate)], check=True, capture_output=True, timeout=15)
        runner(['/usr/bin/nft', '--check', '-f', '-'], input=configs['/etc/ssh/slon-lan.nft'].encode(),
               check=True, capture_output=True, timeout=15)
        runner(['/usr/bin/systemd-analyze', 'verify', str(candidate_unit)], check=True, capture_output=True, timeout=30)
        def create(target, content, mode):
            fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, mode)
            created.append(target)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
        try:
            create(host, private, 0o600)
            create(keys, b'', 0o644)
            create(sshd, configs['/etc/ssh/sshd_config_slon'].encode(), 0o644)
            create(firewall, configs['/etc/ssh/slon-lan.nft'].encode(), 0o644)
            create(unit, configs['/etc/systemd/system/slon-lan-ssh.service'].encode(), 0o644)
            runner(['/usr/bin/systemctl', 'daemon-reload'], check=True, capture_output=True, timeout=15)
            enable_attempted = True
            runner(['/usr/bin/systemctl', 'enable', '--now', 'slon-lan-ssh.service'],
                   check=True, capture_output=True, timeout=30)
            runner(['/usr/bin/systemctl', 'is-active', '--quiet', 'slon-lan-ssh.service'],
                   check=True, capture_output=True, timeout=15)
        except Exception as error:
            if enable_attempted:
                try:
                    runner(['/usr/bin/systemctl', 'disable', '--now', 'slon-lan-ssh.service'],
                           check=True, capture_output=True, timeout=30)
                except Exception as cleanup_error:
                    raise RuntimeError('Cannot safely stop incomplete SLON endpoint; files retained') from cleanup_error
            for item in reversed(created):
                item.unlink(missing_ok=True)
            runner(['/usr/bin/systemctl', 'daemon-reload'], capture_output=True, timeout=15)
            raise error
    return True


def preserve_phone_addresses(configs, user, old_sshd, old_firewall):
    """Keep existing SLON phone allow-list entries across reinstalls."""
    from ssh_policy import allow_address
    import ipaddress
    sshd_matches = re.findall(r'^\s*AllowUsers\s+([^\n#]+)', old_sshd, re.MULTILINE)
    firewall_matches = re.findall(r'tcp\s+dport\s+2222\s+ip\s+saddr\s*!=\s*\{([^}]*)\}\s*drop', old_firewall)
    if len(sshd_matches) != 1 or len(firewall_matches) != 1:
        raise ValueError('Cannot safely preserve existing SLON phone addresses')
    entries = set(sshd_matches[0].split())
    for candidate in firewall_matches[0].split(','):
        candidate = candidate.strip()
        try:
            address = ipaddress.ip_address(candidate)
        except ValueError as exc:
            raise ValueError('Invalid existing SLON phone address') from exc
        if address.version == 4 and f'{user}@{address}' in entries and not address.is_loopback:
            configs['/etc/ssh/sshd_config_slon'], configs['/etc/ssh/slon-lan.nft'] = allow_address(
                configs['/etc/ssh/sshd_config_slon'], configs['/etc/ssh/slon-lan.nft'], user, str(address))
    return configs


def run(*args):
    subprocess.run(args, check=True)


def setup_error_code(error):
    """Return a safe, stable diagnostic without exposing subprocess output."""
    if isinstance(error, RuntimeError) and 'files retained' in str(error):
        return 'rollback_incomplete'
    if isinstance(error, ValueError):
        message = str(error)
        if 'partial' in message or 'already exists' in message or 'already running' in message:
            return 'existing_endpoint'
        if 'Unsafe' in message or 'conditional' in message or 'Unexpected' in message:
            return 'unsupported_config'
    if isinstance(error, FileNotFoundError):
        return 'missing_dependency'
    if isinstance(error, subprocess.CalledProcessError):
        command = str(error.cmd[0]) if error.cmd else ''
        if command.endswith('/sshd'):
            return 'sshd_failure'
        if command.endswith('/nft'):
            return 'firewall_failure'
        if command.endswith('/systemctl') or command.endswith('/systemd-analyze'):
            return 'service_failure'
        if command.endswith('/runuser'):
            return 'host_key_failure'
    return 'setup_failure'


def install_device_manager():
    """Install the polkit helper and its imports outside user-writable paths."""
    destination = Path('/usr/local/lib/slon')
    destination.mkdir(mode=0o755, parents=True, exist_ok=True)
    for path in (destination, destination.parent, destination.parent.parent):
        info = path.lstat()
        if path.is_symlink() or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError(f'Unsafe helper directory: {path}')
    for name in ('device_authorizations.py', 'ssh_policy.py', 'address_challenge.py', 'address_policy.py',
                 'address_listener.py', 'address_service.py', 'address_setup.py', 'slon-address-recovery.service',
                 'relay_service_admin.py', 'device_admin.py'):
        target = destination / name
        temporary = destination / ('.' + name + '.new')
        if temporary.exists() or temporary.is_symlink():
            raise ValueError(f'Unexpected helper temporary file: {temporary}')
        with temporary.open('x') as stream:
            stream.write((HERE / name).read_text())
        temporary.chmod(0o755 if name in ('device_admin.py', 'relay_service_admin.py') else 0o644)
        os.replace(temporary, target)


def migrate_endpoint_runtime(home, config=Path('/etc/ssh/sshd_config_slon'),
                             runner=subprocess.run):
    """Migrate the endpoint runtime and expose the authenticated key to SLON.

    Validate the new configuration before replacing it. HUP only reloads the
    listening sshd; existing SSH sessions continue to run.
    """
    from device_admin import atomic_write

    installed = Path(home) / '.local/opt/slon-flutter/runtime/server/slon.py'
    if not config.exists() or not installed.is_file():
        return False
    if config.is_symlink() or not config.is_file():
        raise ValueError('Unsafe SLON SSH configuration')
    original = config.read_text()
    pattern = re.compile(r'^ForceCommand /usr/bin/python3 (\S+/server/slon\.py)[ \t]*$', re.MULTILINE)
    matches = list(pattern.finditer(original))
    if len(matches) != 1:
        raise ValueError('Unexpected SLON SSH command')
    old_server = Path(matches[0].group(1))
    if not old_server.is_absolute() or not old_server.resolve().is_relative_to(Path(home).resolve()):
        raise ValueError('SLON SSH command points outside the user home')
    if not re.fullmatch(r'[A-Za-z0-9_./-]+', str(installed)):
        raise ValueError('Unsupported SLON runtime path')
    updated = pattern.sub(lambda _: f'ForceCommand /usr/bin/python3 {installed}', original, count=1)
    # This dedicated configuration is intentionally simple. Includes and Match
    # blocks can alter the effective directive and need explicit migration.
    if re.search(r'^[ \t]*(?:Match|Include)\b', updated, re.MULTILINE | re.IGNORECASE):
        raise ValueError('Unsupported conditional SLON SSH configuration')
    expose = re.compile(r'^[ \t]*ExposeAuthInfo[ \t]+[^\s#]+[^\n]*$', re.MULTILINE | re.IGNORECASE)
    found = list(expose.finditer(updated))
    if len(found) > 1:
        raise ValueError('Unexpected SSH ExposeAuthInfo configuration')
    if found:
        updated = expose.sub('ExposeAuthInfo yes', updated, count=1)
    else:
        updated = 'ExposeAuthInfo yes\n' + updated
    if updated == original:
        return False
    fd, candidate = tempfile.mkstemp(prefix='.slon-sshd-', dir=config.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(updated)
        runner(['/usr/bin/sshd', '-t', '-f', candidate], check=True, capture_output=True)
    finally:
        os.unlink(candidate)
    active = runner(['/usr/bin/systemctl', 'is-active', '--quiet', 'slon-lan-ssh.service'],
                    check=False, capture_output=True).returncode == 0
    atomic_write(config, updated)
    if active:
        try:
            runner(['/usr/bin/systemctl', 'kill', '--kill-whom=main', '--signal=HUP',
                    'slon-lan-ssh.service'], check=True, capture_output=True)
        except Exception:
            atomic_write(config, original)
            raise
    return True


def migrate_endpoint_service(unit=Path('/etc/systemd/system/slon-lan-ssh.service'), runner=subprocess.run):
    """Add boot recovery only to the exact previously installed SLON unit."""
    if not unit.exists() and not unit.is_symlink():
        return False
    if unit.is_symlink() or not unit.is_file():
        raise ValueError('Unsafe SLON service configuration')
    updated = (HERE / 'slon-lan-ssh.service').read_text()
    line = 'ExecStartPre=/usr/bin/python3 /usr/local/lib/slon/device_admin.py --recover-offline\n'
    if updated.count(line) != 1:
        raise ValueError('Unexpected SLON service template')
    old = updated.replace(line, '', 1)
    original = unit.read_text()
    if original == updated:
        return False
    if original != old:
        # Preserve a locally modified service without guessing its intent.
        return False
    from device_admin import atomic_write
    with tempfile.TemporaryDirectory(prefix='.slon-unit-', dir=unit.parent) as directory:
        candidate = Path(directory) / unit.name
        candidate.write_text(updated)
        runner(['/usr/bin/systemd-analyze', 'verify', str(candidate)], check=True, capture_output=True, timeout=30)
    atomic_write(unit, updated)
    try:
        runner(['/usr/bin/systemctl', 'daemon-reload'], check=True, capture_output=True, timeout=15)
    except Exception:
        atomic_write(unit, original)
        runner(['/usr/bin/systemctl', 'daemon-reload'], capture_output=True, timeout=15)
        raise
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user', default=os.environ.get('SUDO_USER'))
    parser.add_argument('--device-manager-only', action='store_true',
                        help='Install only the privileged device manager, without restarting network services')
    parser.add_argument('--ensure-endpoint', action='store_true',
                        help='Create a missing dedicated SSH endpoint for first-time pairing')
    args = parser.parse_args()
    if os.geteuid() != 0 or not args.user or args.user == 'root':
        parser.error('Run with sudo: sudo python3 network/install.py --user YOUR_USER')
    account = pwd.getpwnam(args.user)
    if args.ensure_endpoint and not args.device_manager_only:
        parser.error('--ensure-endpoint requires --device-manager-only')
    if args.device_manager_only:
        try:
            install_device_manager()
            lockfd = os.open('/run/lock/slon-device-admin.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            with os.fdopen(lockfd, 'r+') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if args.ensure_endpoint and not Path('/etc/ssh/sshd_config_slon').exists():
                    bootstrap_fresh_endpoint(account.pw_name, Path(account.pw_dir), HERE.parent)
                else:
                    migrate_endpoint_runtime(Path(account.pw_dir))
                    migrate_endpoint_service()
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            print('SLON_SETUP_ERROR=' + setup_error_code(error), file=sys.stderr, flush=True)
            raise SystemExit(1) from error
        print('SLON device manager installed')
        return
    install_device_manager()
    home = Path(account.pw_dir)
    repo = HERE.parent
    for binary in ('ssh', 'ssh-keygen', 'sshd', 'nft', 'systemctl', 'tmux'):
        if not shutil.which(binary):
            raise SystemExit(f'Missing dependency: {binary}')
    keys = phone_keys((home / '.ssh/authorized_keys').read_text())
    configs = render(args.user, home, repo)
    existing_sshd = Path('/etc/ssh/sshd_config_slon')
    existing_firewall = Path('/etc/ssh/slon-lan.nft')
    if existing_sshd.exists() and existing_firewall.exists():
        configs = preserve_phone_addresses(configs, args.user, existing_sshd.read_text(), existing_firewall.read_text())
    if not (home / '.ssh/config').is_file():
        raise SystemExit('Restore ~/.ssh/config with the caravan host first')
    # Keep a portable, private copy inside the directory the user already backs up.
    saved = home / '.ssh/slon'
    saved.mkdir(mode=0o700, exist_ok=True)
    saved.chmod(0o700)
    os.chown(saved, account.pw_uid, account.pw_gid)
    key = saved / 'ssh_host_ed25519_key'
    if not key.exists():
        original = Path('/etc/ssh/ssh_host_ed25519_key')
        if original.exists():
            shutil.copyfile(original, key)
        else:
            run('ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key))
    key.chmod(0o600)
    os.chown(key, account.pw_uid, account.pw_gid)
    public = subprocess.check_output(['ssh-keygen', '-y', '-f', str(key)], text=True)
    pub = key.with_suffix('.pub')
    pub.write_text(public)
    pub.chmod(0o644)
    os.chown(pub, account.pw_uid, account.pw_gid)
    phone_key_file = Path('/etc/ssh/slon_phone_authorized_keys')
    existing_keys = phone_key_file.read_text() if phone_key_file.exists() else ''
    configs[str(phone_key_file)] = merge_phone_keys(existing_keys, keys)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    host_target = Path('/etc/ssh/slon_host_ed25519_key')
    if host_target.exists() and host_target.read_bytes() != key.read_bytes():
        raise SystemExit('Installed SLON host key differs from ~/.ssh/slon; refusing to replace it')
    shutil.copyfile(key, host_target)
    host_target.chmod(0o600)
    for name, content in configs.items():
        target = Path(name)
        if target.exists() and target.read_text() != content:
            shutil.copy2(target, str(target) + '.bak-' + stamp)
        target.write_text(content)
        target.chmod(0o644)
    run('/usr/bin/sshd', '-t', '-f', '/etc/ssh/sshd_config_slon')
    run('systemd-analyze', 'verify', '/etc/systemd/system/slon-lan-ssh.service',
        '/etc/systemd/system/caravan-reverse-ssh.service')
    run('systemctl', 'daemon-reload')
    run('systemctl', 'enable', 'slon-lan-ssh.service', 'caravan-reverse-ssh.service')
    run('systemctl', 'restart', 'slon-lan-ssh.service', 'caravan-reverse-ssh.service')
    run('systemctl', 'is-active', 'slon-lan-ssh.service', 'caravan-reverse-ssh.service')
    print('Phone setting: Отпечаток ноутбука')
    run('ssh-keygen', '-lf', str(pub))
    print('Back up the entire ~/.ssh directory, including .ssh/slon. Never add it to Git.')


if __name__ == '__main__':
    main()
