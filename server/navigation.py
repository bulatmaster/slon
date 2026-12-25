#!/usr/bin/env python3
"""Numbered project/tab navigation using stable tmux window IDs."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys


def tmux(*args):
    return subprocess.check_output(['tmux', *args], text=True, timeout=3).rstrip('\n')


def memory_key(group):
    return '@agent_last_' + hashlib.sha256(group.encode()).hexdigest()[:20]


def windows(session):
    fmt = '#{window_id}\x1f#{@tabby_group}\x1f#{@tabby_pinned}\x1f#{window_name}\x1f#{pane_current_path}'
    result = []
    for line in tmux('list-windows', '-t', session, '-F', fmt).splitlines():
        parts = line.split('\x1f')
        if len(parts) != 5 or parts[3].startswith('_tabby_'):
            continue
        wid, group, pinned, _, cwd = parts
        if group in ('', 'Default') and cwd.startswith('/'):
            group = cwd  # Stable even when another folder with the same name opens.
        result.append((wid, 'Pinned' if pinned == '1' else group or 'Default'))
    return result


def recent(session):
    try:
        value = json.loads(tmux('show-options', '-t', session, '-qv', '@agent_recent_windows') or '[]')
        return value if isinstance(value, list) else []
    except ValueError:
        return []


def remember(session, window):
    if tmux('show-options', '-t', session, '-qv', '@agent_preview') == '1':
        return
    history = [window] + [wid for wid in recent(session) if wid != window]
    tmux('set-option', '-t', session, '@agent_recent_windows', json.dumps(history[:100]))
    for wid, group in windows(session):
        if wid == window:
            tmux('set-option', '-t', session, memory_key(group), wid)
            break


def choose(rows, current, mode, number, last=''):
    groups = list(dict.fromkeys(group for _, group in rows))
    if mode == 'group':
        if not 1 <= number <= len(groups):
            return None
        group = groups[number-1]
        candidates = [wid for wid, g in rows if g == group]
        return last if last in candidates else candidates[0]
    group = next((g for wid, g in rows if wid == current), None)
    candidates = [wid for wid, g in rows if g == group]
    return candidates[number-1] if 1 <= number <= len(candidates) else None


def reveal_group(group):
    if group.startswith('/'):
        group = 'Default'  # Tabby still owns a single fallback group.
    subprocess.run([str(Path.home()/'.local/share/agent-terminal/tabby/bin/tabby'),
                    'hook', 'toggle-group-collapse', group, 'expand'],
                   check=True, timeout=3, stdout=subprocess.DEVNULL)


def adjacent_group_number(rows, current, delta):
    groups = list(dict.fromkeys(g for _, g in rows))
    if not groups:
        return None
    group = next((g for wid, g in rows if wid == current), None)
    if group not in groups:
        return 1 if delta > 0 else len(groups)
    return (groups.index(group) + delta) % len(groups) + 1


def main(args):
    mode, digit, client = args
    number = int(digit) or 10
    session = tmux('display-message', '-c', client, '-p', '#{session_id}')
    current = tmux('display-message', '-c', client, '-p', '#{window_id}')
    rows = windows(session)
    if any(group.startswith('/') for _, group in rows):
        # Match the sidebar's project path order, keeping tab order within each group.
        paths = json.loads(tmux('show-options', '-t', session, '-qv', '@tabby_project_tag_keys') or '{}')
        rows.sort(key=lambda item: paths.get(item[1]) or item[1])
    remember(session, current)
    last = ''
    groups = list(dict.fromkeys(g for _, g in rows))
    if mode == 'cycle-group':
        number = adjacent_group_number(rows, current, int(digit))
        if number is None:
            return
        mode = 'group'
    if mode == 'group' and 1 <= number <= len(groups):
        last = tmux('show-options', '-t', session, '-qv', memory_key(groups[number-1]))
    target = choose(rows, current, mode, number, last)
    if target:
        reveal_group(next(g for wid, g in rows if wid == target))
        tmux('switch-client', '-c', client, '-t', session+':'+target)
        remember(session, target)


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except (subprocess.SubprocessError, OSError):
        pass
