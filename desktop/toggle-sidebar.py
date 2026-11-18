#!/usr/bin/env python3
"""Toggle the dock on desktop; open a readable overlay on narrow clients."""
from pathlib import Path
import shlex
import subprocess
import sys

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
        subprocess.run([str(TABBY), 'hook', 'toggle-collapse-sidebar'], check=True)
        return
    command = shlex.join([str(TABBY), 'render', 'sidebar-popup', '--session', session])
    subprocess.run([
        'tmux', 'display-popup', '-c', client, '-E', '-x', '0', '-y', '0',
        '-w', str(width), '-h', '100%', command,
    ], check=True)


if __name__ == '__main__':
    main()
