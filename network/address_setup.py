"""Root-owned installation transaction for local address recovery."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent


def recovery_interface(address, interfaces):
    """Resolve the address selected for pairing to exactly one active interface."""
    from address_service import interface_addresses
    import ipaddress
    if not isinstance(address, str) or ipaddress.ip_address(address).version != 4:
        raise ValueError('Invalid pairing address')
    candidates = {item.get('ifname') for item in interfaces if isinstance(item, dict)
                  and address in interface_addresses([item], item.get('ifname'))}
    if len(candidates) != 1:
        raise ValueError('Pairing address is not on exactly one active interface')
    name = candidates.pop()
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,15}', name) or name in ('.', '..', 'lo'):
        raise ValueError('Invalid network interface')
    return name


def _sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _ensure_enabled(runner, *, repair):
    unit = 'slon-address-recovery.service'
    def state():
        return runner(['/usr/bin/systemctl', 'is-enabled', unit], capture_output=True, timeout=15)
    result = state()
    if result.returncode == 0 and result.stdout.strip() == b'enabled':
        return
    # Only repair explicitly recognized states, after the caller has checked
    # that the existing config and service are exactly SLON's own files.
    if repair and ((result.returncode == 1 and result.stdout.strip() == b'disabled') or
                   (result.returncode == 0 and result.stdout.strip() == b'enabled-runtime')):
        runner(['/usr/bin/systemctl', 'enable', unit], check=True, capture_output=True, timeout=30)
        result = state()
        if result.returncode == 0 and result.stdout.strip() == b'enabled':
            return
    raise ValueError('Cannot confirm address service is enabled at boot')


def recover_address_setup(config, unit, *, runner=subprocess.run, owner_uid=0):
    """Recover an interrupted installation while holding the system lock."""
    journal = config.with_name(config.name + '.install-journal')
    if not journal.exists() and not journal.is_symlink():
        return False
    fd = os.open(journal, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner_uid
                or info.st_mode & 0o077 or info.st_size > 65536):
            raise ValueError('Unsafe address setup journal')
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError('Unsafe address setup journal')
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != {'config', 'unit'} or not all(isinstance(v, str) for v in data.values()):
        raise ValueError('Invalid address setup journal')
    for path, name in ((config, 'config'), (unit, 'unit')):
        if path.exists() or path.is_symlink():
            if (path.is_symlink() or not path.is_file() or path.stat().st_uid != owner_uid
                    or path.stat().st_mode & 0o022 or path.read_text() != data[name]):
                raise ValueError('Address setup files changed during recovery')
    active = runner(['/usr/bin/systemctl', 'is-active', '--quiet', 'slon-address-recovery.service'],
                    capture_output=True, timeout=15)
    if active.returncode == 0:
        if not config.is_file() or not unit.is_file():
            raise ValueError('Cannot recover incomplete active address service')
        enabled = runner(['/usr/bin/systemctl', 'is-enabled', 'slon-address-recovery.service'],
                         capture_output=True, timeout=15)
        if enabled.returncode != 0 or enabled.stdout.strip() != b'enabled':
            raise ValueError('Cannot confirm active address service startup')
        journal.unlink()
        _sync_directory(journal.parent)
        return True
    if active.returncode not in (3, 4):
        raise ValueError('Cannot determine address service state')
    enabled = runner(['/usr/bin/systemctl', 'is-enabled', 'slon-address-recovery.service'],
                     capture_output=True, timeout=15)
    state = enabled.stdout.strip()
    if state == b'enabled' and enabled.returncode == 0:
        if not unit.is_file():
            raise ValueError('Cannot safely disable incomplete address service')
        runner(['/usr/bin/systemctl', 'disable', '--now', 'slon-address-recovery.service'],
               check=True, capture_output=True, timeout=30)
    elif state not in (b'disabled', b'not-found') or enabled.returncode not in (1, 4):
        raise ValueError('Cannot determine address service startup state')
    for path in (unit, config):
        path.unlink(missing_ok=True)
        _sync_directory(path.parent)
    runner(['/usr/bin/systemctl', 'daemon-reload'], check=True, capture_output=True, timeout=15)
    journal.unlink()
    _sync_directory(journal.parent)
    return True


def bootstrap_address_recovery(user, address, interfaces, *, system_root=Path('/'),
                               runner=subprocess.run, owner_uid=0):
    """Create a fresh service without replacing an existing system setup."""
    if not isinstance(user, str) or user == 'root' or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', user):
        raise ValueError('Invalid account')
    interface = recovery_interface(address, interfaces)
    root = Path(system_root)
    config = root / 'etc/ssh/slon-address-recovery.json'
    unit = root / 'etc/systemd/system/slon-address-recovery.service'
    data = (json.dumps({'user': user, 'interface': interface}, separators=(',', ':')) + '\n').encode()
    definition = (HERE / 'slon-address-recovery.service').read_bytes()
    for parent in (config.parent, unit.parent):
        info = parent.stat()
        if parent.is_symlink() or not parent.is_dir() or info.st_uid != owner_uid or info.st_mode & 0o022:
            raise ValueError('Unsafe system directory for address recovery')
    recover_address_setup(config, unit, runner=runner, owner_uid=owner_uid)
    if config.exists() or config.is_symlink() or unit.exists() or unit.is_symlink():
        if (not config.is_symlink() and config.is_file() and config.stat().st_uid == owner_uid
                and not config.stat().st_mode & 0o022 and config.read_bytes() == data
                and not unit.is_symlink() and unit.is_file() and unit.stat().st_uid == owner_uid
                and not unit.stat().st_mode & 0o022 and unit.read_bytes() == definition):
            active = runner(['/usr/bin/systemctl', 'is-active', '--quiet', 'slon-address-recovery.service'],
                            capture_output=True, timeout=15)
            if active.returncode == 0:
                _ensure_enabled(runner, repair=True)
                return False
        raise ValueError('Existing or partial address recovery installation')
    active = runner(['/usr/bin/systemctl', 'is-active', '--quiet', 'slon-address-recovery.service'],
                    capture_output=True, timeout=15)
    if active.returncode not in (3, 4):
        raise ValueError('Address recovery service state is not safely inactive')
    load = runner(['/usr/bin/systemctl', 'show', 'slon-address-recovery.service', '--property=LoadState', '--value'],
                  capture_output=True, check=True, timeout=15)
    if load.stdout.strip() != b'not-found':
        raise ValueError('Address recovery service definition already exists')
    runner(['/usr/bin/systemctl', 'is-active', '--quiet', 'slon-lan-ssh.service'],
           check=True, capture_output=True, timeout=15)
    created, enable_attempted, journal_created = [], False, False
    journal = config.with_name(config.name + '.install-journal')
    with tempfile.TemporaryDirectory(prefix='.slon-address-service-', dir=unit.parent) as stage_dir:
        stage = Path(stage_dir) / unit.name
        stage.write_bytes(definition)
        runner(['/usr/bin/systemd-analyze', 'verify', str(stage)], check=True, capture_output=True, timeout=30)
        try:
            fd = os.open(journal, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            journal_created = True
            with os.fdopen(fd, 'w') as stream:
                json.dump({'config': data.decode(), 'unit': definition.decode()}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            _sync_directory(journal.parent)
            for path, content in ((config, data), (unit, definition)):
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o644)
                created.append(path)
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
            for directory in {config.parent, unit.parent}:
                fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            runner(['/usr/bin/systemctl', 'daemon-reload'], check=True, capture_output=True, timeout=15)
            enable_attempted = True
            runner(['/usr/bin/systemctl', 'enable', '--now', 'slon-address-recovery.service'],
                   check=True, capture_output=True, timeout=30)
            runner(['/usr/bin/systemctl', 'is-active', '--quiet', 'slon-address-recovery.service'],
                   check=True, capture_output=True, timeout=15)
            _ensure_enabled(runner, repair=False)
            journal.unlink()
            _sync_directory(journal.parent)
        except Exception as error:
            if enable_attempted:
                try:
                    runner(['/usr/bin/systemctl', 'disable', '--now', 'slon-address-recovery.service'],
                           check=True, capture_output=True, timeout=30)
                except Exception as cleanup_error:
                    raise RuntimeError('Cannot safely stop address recovery; files retained') from cleanup_error
            for item in reversed(created):
                item.unlink(missing_ok=True)
            runner(['/usr/bin/systemctl', 'daemon-reload'], capture_output=True, timeout=15)
            if journal_created:
                journal.unlink(missing_ok=True)
                _sync_directory(journal.parent)
            raise error
    return True
