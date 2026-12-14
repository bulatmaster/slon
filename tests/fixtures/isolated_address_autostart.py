#!/usr/bin/env python3
"""Check address-service enablement against a disposable user systemd unit."""
import os
from pathlib import Path
import subprocess
import sys
import uuid

repo = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(repo / 'network'))
from address_setup import _ensure_enabled

name = 'slon-address-test-' + uuid.uuid4().hex + '.service'
unit_dir = Path.home() / '.config/systemd/user'
unit_dir.mkdir(parents=True, exist_ok=True)
unit = unit_dir / name
fd = os.open(unit, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
with os.fdopen(fd, 'w') as stream:
    stream.write('[Unit]\nDescription=Disposable SLON test\n[Service]\n'
                 'ExecStart=/usr/bin/sleep 120\n[Install]\nWantedBy=default.target\n')


def systemctl(*args, check=True):
    return subprocess.run(['/usr/bin/systemctl', '--user', *args], capture_output=True,
                          check=check, timeout=20)


def runner(args, **kwargs):
    if args[-1] != 'slon-address-recovery.service':
        raise ValueError('Unexpected unit in isolated test')
    return subprocess.run([args[0], '--user', *args[1:-1], name], **kwargs)


try:
    systemctl('daemon-reload')
    systemctl('start', name)
    pid = systemctl('show', name, '--property=MainPID', '--value').stdout.strip()
    if pid in (b'', b'0'):
        raise RuntimeError('Test service did not start')
    if systemctl('is-enabled', name, check=False).stdout.strip() != b'disabled':
        raise RuntimeError('Test service unexpectedly enabled')
    _ensure_enabled(runner, repair=True)
    if systemctl('is-enabled', name).stdout.strip() != b'enabled':
        raise RuntimeError('Persistent enablement failed')
    if systemctl('show', name, '--property=MainPID', '--value').stdout.strip() != pid:
        raise RuntimeError('Enabling restarted the running service')
    systemctl('disable', name)
    systemctl('enable', '--runtime', name)
    if systemctl('is-enabled', name).stdout.strip() != b'enabled-runtime':
        raise RuntimeError('Runtime-only state was not established')
    _ensure_enabled(runner, repair=True)
    if systemctl('is-enabled', name).stdout.strip() != b'enabled':
        raise RuntimeError('Runtime-only enablement did not become persistent')
    if systemctl('show', name, '--property=MainPID', '--value').stdout.strip() != pid:
        raise RuntimeError('Repair restarted the running service')
    print('Real systemd: disabled and runtime-only services became persistently enabled without restart.')
finally:
    systemctl('disable', '--now', name, check=False)
    systemctl('disable', '--runtime', name, check=False)
    unit.unlink(missing_ok=True)
    systemctl('daemon-reload', check=False)
