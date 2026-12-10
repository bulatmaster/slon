#!/usr/bin/env python3
"""Toggle the dock on desktop; open a readable overlay on narrow clients."""
from pathlib import Path
import os
import shlex
import subprocess
import sys
import tempfile

TABBY = Path.home() / '.local/share/agent-terminal/tabby/bin/tabby'


def geometry(columns):
    # Keep 60 columns for terminal content before choosing an overlay.
    return columns < 100, min(44, columns)


def main():
    client = sys.argv[1]
    info = subprocess.check_output([
        'tmux', 'display-message', '-c', client, '-p',
        '#{client_width}|#{session_id}',
    ], text=True).strip()
    columns, session = info.split('|')
    overlay, width = geometry(int(columns))
    if not overlay:
        env = dict(os.environ, TABBY_INVOKING_TTY=client)
        subprocess.run([str(TABBY), 'hook', 'toggle-collapse-sidebar'], env=env, check=True)
        return
    cache = Path.home() / '.cache/agent-terminal'
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='popup-key-', dir=cache) as temporary:
        key_file = Path(temporary) / 'key'
        command = shlex.join(['env', f'AGENT_POPUP_KEY_FILE={key_file}', str(TABBY),
                              'render', 'sidebar-popup', '--session', session])
        subprocess.run([
            'tmux', 'display-popup', '-c', client, '-E', '-x', '0', '-y', '0',
            '-w', str(width), '-h', '100%', command,
        ], check=True)
        if key_file.exists():
            key = key_file.read_text().strip()
            allowed = {f'User{i}' for i in [*range(8), *range(20, 40)]}
            if key in allowed:
                subprocess.run(['tmux', 'send-keys', '-K', '-c', client, key], check=True)


if __name__ == '__main__':
    main()
