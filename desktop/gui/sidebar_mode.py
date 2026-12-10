#!/usr/bin/env python3
"""Coordinate the native sidebar with Tabby's shared tmux layout."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

SOCKET = os.environ.get('SLON_SOCKET', 'agent-terminal')
SESSION = os.environ.get('SLON_SESSION', 'projects')
PREFIX = os.environ.get('TABBY_RUNTIME_PREFIX', 'agent-terminal-')
SOCKET_DIR = Path(os.environ.get('AGENT_GUI_SOCKET_DIR', '/tmp'))


def tmux(*args):
    return subprocess.run(['tmux', '-L', SOCKET, *args], text=True,
                          capture_output=True, check=True, timeout=5).stdout.strip()


def option(name, value=None):
    if value is None:
        return tmux('show-options', '-qv', '-t', SESSION, name)
    return tmux('set-option', '-t', SESSION, name, value)


def request(enabled):
    sid = tmux('display-message', '-p', '-t', SESSION, '#{session_id}')
    path = SOCKET_DIR / f'{PREFIX}tabby-daemon-{sid}.sock'
    message = {'type': 'input', 'target': {'kind': 'sidebar-popup', 'instance': 'native-mode'},
               'payload': {'type': 'action', 'resolved_action':
                           'slon_native_sidebar_on' if enabled else 'slon_native_sidebar_off'}}
    end = time.monotonic() + 8
    last_sent = 0.0
    clean_since = None
    while True:
        try:
            with socket.socket(socket.AF_UNIX) as conn:
                conn.settimeout(2)
                conn.connect(str(path))
                conn.sendall((json.dumps(message) + '\n').encode())
            last_sent = time.monotonic()
            break
        except OSError:
            if time.monotonic() >= end:
                raise
            time.sleep(.1)
    while time.monotonic() < end:
        if tmux('show-options', '-gqv', '@slon_native_sidebar') == ('1' if enabled else '0'):
            if not enabled:
                return
            # The daemon sets the flag before deleting panes. Its initial
            # renderer spawn can also finish after the first cleanup request.
            panes = tmux('list-panes', '-s', '-t', '=' + SESSION,
                         '-F', '#{pane_start_command}')
            if 'render sidebar' not in panes and 'sidebar-renderer' not in panes:
                if clean_since is None:
                    clean_since = time.monotonic()
                if time.monotonic() - clean_since >= .5:
                    return
            else:
                clean_since = None
                if time.monotonic() - last_sent >= .5:
                    with socket.socket(socket.AF_UNIX) as conn:
                        conn.settimeout(2)
                        conn.connect(str(path))
                        conn.sendall((json.dumps(message) + '\n').encode())
                    last_sent = time.monotonic()
        time.sleep(.1)
    raise RuntimeError('Tabby did not acknowledge the native sidebar mode')


def attach(tty):
    """A normal terminal takes control, while mobile keeps its own layout."""
    if not tty:
        return
    native_tty = option('@slon_native_tty')
    if not native_tty or tty == native_tty or option('@slon_device') == 'mobile':
        return
    clients = tmux('list-clients', '-t', SESSION, '-F', '#{client_tty}').splitlines()
    if tty not in clients:
        return
    request(False)
    # Make the desktop wrapper wait for a click instead of closing on detach.
    option('@slon_owner', 'terminal-' + str(os.getpid()))
    option('@slon_device', 'terminal')
    try:
        tmux('detach-client', '-t', native_tty)
    except subprocess.CalledProcessError:
        pass


def detached(tty):
    native_tty = option('@slon_native_tty')
    # tmux may expand client_tty to an empty string after the client is gone.
    # In that case check whether the recorded native client is still attached.
    if not native_tty or (tty and tty != native_tty) or option('@slon_device') == 'mobile':
        return
    attached = tmux('list-clients', '-t', '=' + SESSION, '-F', '#{client_tty}').splitlines()
    if native_tty not in attached:
        request(False)
        option('@slon_native_tty', '')


def main():
    action = sys.argv[1]
    if action == 'on':
        option('@slon_native_tty', sys.argv[2])
        request(True)
    elif action == 'off':
        if option('@slon_device') != 'mobile':
            request(False)
            option('@slon_native_tty', '')
    elif action == 'attached':
        attach(sys.argv[2] if len(sys.argv) > 2 else '')
    elif action == 'detached':
        detached(sys.argv[2] if len(sys.argv) > 2 else '')
    else:
        raise ValueError('Unknown sidebar mode')


if __name__ == '__main__':
    try:
        main()
    except (OSError, subprocess.SubprocessError, RuntimeError, IndexError) as error:
        detail = getattr(error, 'stderr', None) or str(error)
        print(f'SLON sidebar: {detail}', file=sys.stderr)
        sys.exit(1)
