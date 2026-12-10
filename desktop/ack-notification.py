#!/usr/bin/env python3
"""Clear an unread badge only after a continuous two-second visit."""
from pathlib import Path
import os
import re
import subprocess
import sys
import time
import uuid
from navigation import remember, windows

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
import visit_history as history

DELAY = 2.0


def tmux(*args):
    return subprocess.check_output(['tmux', *args], text=True, timeout=3).strip()


def main(args):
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
