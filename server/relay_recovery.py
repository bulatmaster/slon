"""Finish safe, already-authorized relay updates without a polkit prompt."""
import os
import re
import subprocess
from pathlib import Path

try:
    from . import relay_setup
    from .relay_setup_cli import setup_lock
except ImportError:
    import relay_setup
    from relay_setup_cli import setup_lock


def recover_ready_rotations(*, home=None, runner=subprocess.run, recover=relay_setup.recover_rotation):
    root = Path(home or Path.home()) / '.config/slon/relays'
    if not root.is_dir():
        return

    def already_retired(action, service_id, password=''):
        if action != 'retire':
            raise ValueError('Восстановление требует системного разрешения')
        unit = f'slon-relay-{os.getuid()}-{service_id}.service'
        result = runner(['/usr/bin/systemctl', 'is-enabled', unit],
                        capture_output=True, text=True, timeout=15)
        # A missing unit or an unavailable systemd is not proof of retirement.
        if result.returncode != 1 or result.stdout.strip() != 'disabled':
            raise ValueError('Предыдущая служба ещё не снята с автозапуска')

    try:
        with setup_lock():
            for path in root.glob('*.rotation.json'):
                base_id = path.name.removesuffix('.rotation.json')
                if not re.fullmatch(r'[a-f0-9]{20}', base_id):
                    continue
                try:
                    recover(base_id, home=home, request=already_retired, runner=runner)
                except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                    # Preserve the journal and both services until a safe retry.
                    continue
    except (OSError, ValueError):
        # A concurrent setup owns the lock, or configuration is unavailable.
        return
