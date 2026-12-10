#!/usr/bin/env python3
"""Install the native SLON identity without rebuilding its terminal backend."""
from pathlib import Path
import shutil
import subprocess

root = Path(__file__).resolve().parents[1]
apps = Path.home() / '.local/share/applications'
apps.mkdir(parents=True, exist_ok=True)
entry = f'''[Desktop Entry]
Type=Application
Name=SLON
Comment=Терминалы агентов с графической панелью проектов
Exec=/usr/bin/python3 "{root}/desktop/gui/native.py"
Icon={root}/assets/icon.png
Terminal=false
Categories=System;TerminalEmulator;
StartupNotify=true
StartupWMClass=slon
'''
(apps / 'slon.desktop').write_text(entry)
# Compatibility for old pinned launchers and already-running Alacritty app IDs.
for name in ('agent-terminal.desktop', 'Alacritty.desktop'):
    content = entry + 'NoDisplay=true\n'
    if name == 'Alacritty.desktop':
        content = content.replace('StartupWMClass=slon', 'StartupWMClass=Alacritty')
    (apps / name).write_text(content)
if shutil.which('update-desktop-database'):
    subprocess.run(['update-desktop-database', str(apps)], check=True)
print('Installed slon.desktop: SLON')
