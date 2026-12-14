#!/usr/bin/env python3
"""Clear an unread badge only after a continuous two-second visit."""
from pathlib import Path
import os
import re
import socket
import fcntl
import subprocess
import sys
import time
import uuid
from navigation import remember, windows

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
import visit_history as history

DELAY = 2.0


def notify_desktop(window):
    runtime = os.environ.get('XDG_RUNTIME_DIR')
    if not runtime:
        return
    directory = Path(runtime) / 'slon-desktop-events'
    if not directory.is_dir():
        return
    data = (str(time.monotonic_ns()) + ' ' + window + '\n').encode()
    for path in directory.glob('*.sock'):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
                peer.settimeout(.05)
                peer.connect(str(path))
                peer.sendall(data)
        except (ConnectionRefusedError, FileNotFoundError):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        except OSError:
            pass


def tmux(*args):
    return subprocess.check_output(['tmux', *args], text=True, timeout=3).strip()


def main(args):
    retry = bool(args and args[0] == '--retry')
    if retry:
        time.sleep(.15)
        args = args[1:]
    waiting = args[0] == '--wait'
    session, window = args[1:3] if waiting else args[:2]
    if not re.fullmatch(r'\$\d+', session) or not re.fullmatch(r'@\d+', window):
        return
    if waiting:
        token = args[3]
        if not re.fullmatch('[0-9a-f]{32}', token):
            return
        time.sleep(DELAY)
        # Evaluate and clear atomically in tmux. Leaving and returning creates
        # a new token, so an older timer cannot dismiss a newer brief visit.
        condition = '#{&&:#{==:#{@agent_view_token},' + token + '},#{&&:#{==:#{window_id},' + window + '},#{>:#{session_attached},0}}}'
        tmux('if-shell', '-t', session, '-F', condition,
             'set-option -w -t ' + window + ' -u @agent_attention')
        return
    if len(args) > 2:
        # run-shell may start without TMUX, including on named servers.
        os.environ['TMUX'] = args[2] + ',0,0'
    session_name = tmux('display-message', '-p', '-t', session, '#{session_name}')
    socket_name = Path(os.environ.get('TMUX', '').split(',')[0]).name
    name = re.sub(r'[^a-zA-Z0-9_-]', '_', socket_name + '-' + session_name)
    directory = Path.home() / '.cache/slon/control'
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / (name + '.lock')).open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if not retry:
                subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--retry', *args],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            return  # Never block the tmux hook while the API holds the lock.
        if tmux('display-message', '-p', '-t', session, '#{window_id}') != window:
            return
        notify_desktop(window)
        if tmux('show-options', '-t', session, '-qv', '@agent_preview') != '1':
            history.observe(tmux, session, window, [wid for wid, _ in windows(session)])
        remember(session, window)
        token = uuid.uuid4().hex
        tmux('set-option', '-t', session, '@agent_view_token', token)
        if tmux('show-options', '-t', session, '-qv', '@agent_preview') == '1':
            return
        if tmux('show-options', '-w', '-t', window, '-qv', '@agent_attention') != '1':
            return
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--wait', session, window, token],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except (subprocess.SubprocessError, OSError):
        pass  # A closed session/window needs no acknowledgement.
