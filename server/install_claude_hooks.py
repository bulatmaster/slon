#!/usr/bin/env python3
"""Merge SLON's Claude Code hooks without changing other notification settings."""
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import tempfile
import time

if __package__:
    from .notify import CLAUDE_ATTENTION
else:
    from notify import CLAUDE_ATTENTION


def install():
    home = Path.home()
    directory = Path(os.environ.get('CLAUDE_CONFIG_DIR') or home / '.claude')
    settings = directory / 'settings.json'
    if not settings.exists() and not shutil.which('claude'):
        return
    settings = settings.resolve()
    original = settings.read_text() if settings.exists() else None
    config = json.loads(original) if original is not None else {}
    hooks = config.setdefault('hooks', {})
    script = Path(__file__).resolve().with_name('notify.py')
    command = shlex.join(['python3', str(script), 'claude'])
    # Older installs registered desktop/notify.py, now a link to the same handler.
    commands = {command}
    for path in (home / 'Projects/slon/desktop', home / 'Projects/_environment/agent-terminal',
                 home / '.local/opt/slon-flutter/runtime/server'):
        if (path / 'notify.py').is_file():
            commands.add(shlex.join(['python3', str(path / 'notify.py'), 'claude']))
    changed = False
    for event, matcher in [('Stop', None), ('Notification', '|'.join(CLAUDE_ATTENTION))]:
        entries = hooks.setdefault(event, [])
        if any(h.get('command') in commands for e in entries for h in e.get('hooks', [])):
            continue
        entry = {'hooks': [{'type': 'command', 'command': command, 'timeout': 8}]}
        if matcher:
            entry['matcher'] = matcher
        entries.append(entry)
        changed = True
    if not changed:
        return
    if original is not None:
        backup = home / '.cache/agent-terminal/config-backups' / str(time.time_ns())
        backup.mkdir(parents=True, mode=0o700)
        shutil.copy2(settings, backup / 'claude-settings.json')
    settings.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=settings.parent, delete=False) as tmp:
        tmp.write(json.dumps(config, ensure_ascii=False, indent=2) + '\n')
    try:
        if (settings.read_text() if settings.exists() else None) != original:
            raise RuntimeError('Claude settings changed during installation')
        os.replace(tmp.name, settings)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    print('SLON: Claude Stop/Notification hooks installed.')


if __name__ == '__main__':
    try:
        install()
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError) as error:
        sys.exit(f'Cannot install Claude notifications: {error}')
