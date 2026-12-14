#!/usr/bin/env python3
"""Move known SLON SSH and cleanup-service references to the installed runtime."""
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile

home = Path.home()
runtime = Path(sys.argv[1])
source = Path(sys.argv[2]).resolve()


def replace_file(path, contents):
    backup = path.with_name(path.name + '.slon-backup')
    if not backup.exists() and not backup.is_symlink():
        shutil.copy2(path, backup, follow_symlinks=False)
    fd, temp = tempfile.mkstemp(prefix='.slon-', dir=path.parent)
    try:
        os.fchmod(fd, path.stat().st_mode & 0o777)
        with os.fdopen(fd, 'w') as stream:
            stream.write(contents)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


keys = home / '.ssh/authorized_keys'
if keys.is_file() and not keys.is_symlink():
    contents = keys.read_text()
    old_paths = {str(source / 'server/slon.py'), str(home / 'Projects/_environment/slon/server/slon.py')}
    updated = contents
    for old in old_paths:
        updated = updated.replace('command="/usr/bin/python3 ' + old + '"',
                                  'command="/usr/bin/python3 ' + str(runtime / 'server/slon.py') + '"')
    if updated != contents:
        replace_file(keys, updated)

# Remove only launchers and the Alacritty link created by the old SLON setup.
apps = home / '.local/share/applications'
for name in ('Alacritty.desktop', 'agent-terminal.desktop'):
    entry = apps / name
    if entry.is_file() and 'desktop/gui/native.py' in entry.read_text():
        backup = entry.with_name(entry.name + '.slon-backup')
        if not backup.exists():
            shutil.copy2(entry, backup)
        entry.unlink()
alacritty = home / '.config/alacritty/alacritty.toml'
if alacritty.is_symlink() and alacritty.resolve() == source / 'desktop/alacritty.toml':
    backup = alacritty.with_name(alacritty.name + '.slon-backup')
    if not backup.exists() and not backup.is_symlink():
        shutil.copy2(alacritty, backup, follow_symlinks=False)
    alacritty.unlink()

# Preserve an existing cleanup timer, without replacing unrelated user units.
unit_dir = home / '.config/systemd/user'
service = unit_dir / 'agent-terminal-memory-cleanup.service'
timer = unit_dir / 'agent-terminal-memory-cleanup.timer'
wanted = unit_dir / 'timers.target.wants/agent-terminal-memory-cleanup.timer'
changed = False
if service.is_file() and 'desktop/memory.py cleanup' in service.read_text():
    replace_file(service, '[Unit]\nDescription=Thaw sleeping agents whose terminal was closed\n\n'
                 '[Service]\nType=oneshot\nExecStart=/usr/bin/python3 %h/.local/opt/slon-flutter/runtime/server/memory.py cleanup\n')
    changed = True
if timer.is_symlink() and timer.resolve() == source / 'desktop/systemd/agent-terminal-memory-cleanup.timer':
    replace_file(timer, timer.read_text())
    changed = True
if wanted.is_symlink() and wanted.resolve() == source / 'desktop/systemd/agent-terminal-memory-cleanup.timer':
    backup = wanted.with_name(wanted.name + '.slon-backup')
    if not backup.exists() and not backup.is_symlink():
        shutil.copy2(wanted, backup, follow_symlinks=False)
    temp = wanted.with_name(wanted.name + '.slon-new')
    temp.symlink_to('../agent-terminal-memory-cleanup.timer')
    os.replace(temp, wanted)
    changed = True
if changed and os.environ.get('SLON_SKIP_SYSTEMD') != '1' and str(home) == pwd.getpwuid(os.getuid()).pw_dir:
    subprocess.run(['systemctl', '--user', 'daemon-reload'], check=True)
