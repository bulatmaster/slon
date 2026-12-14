#!/usr/bin/env python3
"""Exercise relay recovery decisions against disposable user systemd units."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from server import relay_recovery, relay_setup
from server.relay_config import DEFAULT


def systemctl(*args, check=True):
    return subprocess.run(['/usr/bin/systemctl', '--user', *args], text=True,
                          capture_output=True, check=check, timeout=20)


def main():
    original_home = Path.home()
    unit_dir = original_home / '.config/systemd/user'
    unit_dir.mkdir(parents=True, exist_ok=True)
    base_id, old_id, new_id = (uuid.uuid4().hex[:20] for _ in range(3))
    uid = os.getuid()
    names = [f'slon-relay-{uid}-{item}.service' for item in (old_id, new_id)]
    paths = [unit_dir / name for name in names]
    if any(path.exists() or path.is_symlink() for path in paths):
        raise RuntimeError('Test unit name already exists')
    with tempfile.TemporaryDirectory(prefix='slon-systemd-recovery-') as directory:
        home = Path(directory)
        root = home / '.config/slon/relays'
        root.mkdir(parents=True)
        journal = root / (base_id + '.rotation.json')
        config = {**DEFAULT, 'target': 'root@relay.example', 'jump': '', 'serviceId': new_id}
        journal.write_text(json.dumps({'oldId': old_id, 'newId': new_id, 'config': config,
                                       'previousPointer': None, 'previousActive': None}))
        for path in paths:
            path.write_text('[Unit]\nDescription=Disposable SLON test\n[Service]\n'
                            'ExecStart=/usr/bin/sleep 120\n[Install]\nWantedBy=default.target\n')
        def runner(args, **kwargs):
            return subprocess.run([args[0], '--user', *args[1:]], **kwargs)
        activated = []
        def recover(identifier, **kwargs):
            return relay_setup.recover_rotation(identifier, **kwargs, verify=lambda _: None,
                                               activate_config=activated.append)
        try:
            systemctl('daemon-reload')
            for name in names:
                systemctl('enable', '--now', name)
            old_pid = systemctl('show', names[0], '--property=MainPID', '--value').stdout.strip()
            if old_pid in ('', '0'):
                raise RuntimeError('Test service did not start')
            with patch('server.relay_setup_cli.Path.home', return_value=home):
                relay_recovery.recover_ready_rotations(home=home, runner=runner, recover=recover)
                if not journal.exists() or activated:
                    raise RuntimeError('Recovery touched an enabled previous service')
                systemctl('disable', names[0])
                if systemctl('show', names[0], '--property=MainPID', '--value').stdout.strip() != old_pid:
                    raise RuntimeError('Retiring stopped the previous process')
                relay_recovery.recover_ready_rotations(home=home, runner=runner, recover=recover)
            if journal.exists() or activated != [config]:
                raise RuntimeError('Recovery did not complete after retirement')
            if relay_setup.active_service_id(base_id, home=home) != new_id:
                raise RuntimeError('New service was not selected')
            if systemctl('show', names[0], '--property=MainPID', '--value').stdout.strip() != old_pid:
                raise RuntimeError('Recovery interrupted the previous process')
            print('Real systemd: recovery waited for retirement and preserved the running old process.')
        finally:
            for name in names:
                systemctl('disable', '--now', name, check=False)
                systemctl('reset-failed', name, check=False)
            for path in paths:
                path.unlink(missing_ok=True)
            systemctl('daemon-reload', check=False)


if __name__ == '__main__':
    main()
