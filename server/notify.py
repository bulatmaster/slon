#!/usr/bin/env python3
"""Forward real agent events / terminal bells as SLON desktop notifications."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
ICON = ROOT.parent / 'assets/icon.png'
CLAUDE_ATTENTION = ('permission_prompt', 'elicitation_dialog', 'elicitation_url_dialog', 'agent_needs_input')
STATE = Path.home() / '.local/state/agent-terminal/notifications'


def tmux(*args):
    # Empty trailing tmux fields are meaningful when context() splits columns.
    return subprocess.check_output(['tmux', '-L', 'agent-terminal', *args], text=True, timeout=3).rstrip('\n')


def context(target):
    if not re.fullmatch(r'[%@]\d+', target):
        return None
    fmt = '#{pane_id}\t#{window_id}\t#{pane_current_command}\t#{pane_current_path}\t#{pane_title}\t#{@tabby_group}\t#{pane_active}\t#{window_name}\t#{@tabby_name_locked}'
    rows = [r.split('\t') for r in tmux('list-panes', '-t', target, '-F', fmt).splitlines()]
    rows = [r for r in rows if len(r) == 9 and 'sidebar' not in r[2] and 'header' not in r[2]]
    if target.startswith('%'):
        rows = [r for r in rows if r[0] == target]
    rows.sort(key=lambda r: (r[2] not in ('codex', 'claude'), r[6] != '1'))
    return rows[0] if rows else None


def session_title(command, title, window_name, name_locked):
    """Keep the CLI's marker separate from the editable session name."""
    if name_locked == '1' or command in ('bash', 'zsh', 'fish', 'sh'):
        return '', window_name
    if command == 'claude':
        marker = re.match(r'^✳[\ufe0e\ufe0f]? +', title)
        if marker:
            return '✳', title[marker.end():] or window_name
    return '', title or window_name


def event_kind(source, payload):
    if source == 'codex':
        return 'done' if payload.get('type') == 'agent-turn-complete' else None
    if source == 'claude':
        if payload.get('hook_event_name') == 'Stop':
            return 'done'
        if payload.get('notification_type') in CLAUDE_ATTENTION:
            return 'attention'
        return None
    return 'bell' if source == 'bell' else None


def clean(text):
    return ' '.join(str(text).split())[:180]


def main(argv):
    # Do not change notifications for Konsole, Telegram bot, or another tmux server.
    socket = os.environ.get('TMUX', '').split(',')[0]
    if Path(socket).name != 'agent-terminal':
        return
    source = argv[0]
    if source == 'bell':
        payload = {}
        target = argv[1]
        # Prefer the precise lifecycle hook when it accompanies the terminal bell.
        time.sleep(1)
    else:
        payload = json.loads(argv[1] if source == 'codex' else sys.stdin.read())
        target = os.environ.get('TMUX_PANE', '')
    kind = event_kind(source, payload)
    if not kind:
        return
    row = context(target)
    if row is None:
        return
    pane, window, command, cwd, title, group, active, window_name, name_locked = row
    if source == 'bell' and command not in ('codex', 'claude'):
        return
    project = clean(group if group and group != 'Default' else Path(cwd).name)
    marker, title = session_title(command, title, window_name, name_locked)
    title = clean(title)
    if not title or title.startswith(os.environ.get('USER', '') + '@'):
        title = project
    if marker:
        title = f'{marker}\ufe0e {title}'
    summary = f'🔔 {title}'
    STATE.mkdir(parents=True, exist_ok=True)
    key = socket.replace('/', '_') + window
    # Lock serializes a lifecycle event and BEL from the same turn.
    with (STATE / (key + '.lock')).open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = STATE / (key + '.json')
        try:
            previous = json.loads(path.read_text())
        except (FileNotFoundError, ValueError):
            previous = {}
        now = time.time()
        age = now - previous.get('at', 0)
        event_id = payload.get('turn-id') or ''
        if kind == 'bell' and age < 4:
            return
        if kind != 'bell' and previous.get('kind') == kind and previous.get('event_id') == event_id and age < 2:
            return
        tmux('set-option', '-w', '-t', window, '@agent_attention', '1')
        command = ['notify-send', '--app-name=SLON', f'--icon={ICON}',
                   '--hint=string:desktop-entry:slon', '--category=im.received',
                   '--expire-time=2000', '--print-id']
        if age < 4 and previous.get('id'):
            command += ['--replace-id', str(previous['id'])]
        result = subprocess.check_output(command + [summary], text=True, timeout=5).strip()
        path.write_text(json.dumps({'at': now, 'kind': kind, 'event_id': event_id, 'id': int(result)}))


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except Exception as error:
        # A notification must never block or fail an agent's work.
        print(f'agent-terminal notification: {type(error).__name__}', file=sys.stderr)
