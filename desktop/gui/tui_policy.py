#!/usr/bin/env python3
"""Allow the shared TUI sidebar only for an explicit terminal-tabs client."""
import sys

import sidebar_mode as backend


def main():
    action = sys.argv[1]
    tty = sys.argv[2] if len(sys.argv) > 2 else ''
    if action == 'terminal':
        backend.option('@slon_tui_tty', tty)
        backend.request(False)
        return
    if action in ('on', 'off'):
        backend.option('@slon_tui_tty', '')
    if action == 'detached':
        terminal = backend.option('@slon_tui_tty')
        clients = backend.tmux('list-clients', '-t', '=' + backend.SESSION,
                               '-F', '#{client_tty}').splitlines()
        if terminal and terminal not in clients:
            backend.option('@slon_tui_tty', '')
            if backend.option('@slon_device') != 'mobile':
                backend.request(True)
    request = backend.request

    def guarded_request(enabled):
        # Closing/reconnecting the GUI must never enable a TUI renderer.
        terminal = backend.option('@slon_tui_tty')
        request(enabled or not terminal)

    backend.request = guarded_request
    try:
        backend.main()
    finally:
        backend.request = request


if __name__ == '__main__':
    try:
        main()
    except (OSError, backend.subprocess.SubprocessError, RuntimeError, IndexError) as error:
        print(f'SLON TUI policy: {error}', file=sys.stderr)
        sys.exit(1)
