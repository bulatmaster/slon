"""Read the existing tmux/Tabby state for the native desktop client.

This module does not attach to tmux or modify a session.  The mobile client
and ordinary terminal clients continue to use the same server and windows.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'server'))
import visit_history as history
import sys


FIELDS = (
    'window_id', 'window_index', 'window_name', 'window_active',
    '@tabby_group', '@tabby_pinned', '@tabby_name_locked',
    '@agent_attention', '@agent_sleeping', '@slon_chat_tag',
    'pane_id', 'pane_title', 'pane_current_command', 'pane_current_path',
    'pane_start_command', 'pane_active', 'pane_left', 'pane_width',
    'window_zoomed_flag', 'window_activity',
)
SEPARATOR = '\x1f'


def sidebar_groups(state, mode, today=None):
    if mode != 'activity':
        return state['groups']
    today = today or date.today()
    yesterday = today - timedelta(days=1)
    activity = state['activity']
    windows = [window for group in state['groups'] for window in group['windows']]
    buckets = defaultdict(list)
    for window in sorted(windows, key=lambda w: (-activity.get(w['id'], 0), w['index'])):
        timestamp = activity.get(window['id'], 0)
        day = date.fromtimestamp(timestamp) if timestamp else None
        name = {today: 'Сегодня', yesterday: 'Вчера'}.get(day)
        if name is None:
            name = day.strftime('%d.%m.%Y') if day else 'Дата неизвестна'
        buckets[name].append(window)
    return [{'name': name, 'windows': items, 'collapsed': False, 'depth': 0}
            for name, items in buckets.items()]


def adjacent_visible_window(groups, current, direction):
    """Follow the actual sidebar order, retaining the current collapsed tab."""
    order = [window['id'] for group in groups for window in group['windows']
             if not group['collapsed'] or window['id'] == current]
    if not order:
        return None
    if current not in order:
        return order[0 if direction > 0 else -1]
    return order[(order.index(current) + direction) % len(order)]


def tmux(socket, *args):
    result = subprocess.run(['tmux', '-L', socket, *args], capture_output=True,
                            text=True, timeout=5, check=True)
    return result.stdout.rstrip('\n')


def read_options(text):
    result = {}
    for line in text.splitlines():
        key, separator, value = line.partition(' ')
        if separator:
            try:
                result[key] = shlex.split(value)[0]
            except (ValueError, IndexError):
                result[key] = value
    return result


def close_popup_in_sidebar_order(socket, session, tty, window, command, env, mode='projects'):
    """After confirmation, align Tabby's choice with the desktop sidebar order."""
    next_window = None
    try:
        active = tmux(socket, 'display-message', '-p', '-c', tty, '#{session_name}|#{window_id}')
        if active == session + '|' + window:
            state = snapshot(socket, session)
            next_window = adjacent_visible_window(sidebar_groups(state, mode), window, 1)
            if next_window == window:
                next_window = None
    except (OSError, subprocess.SubprocessError, RuntimeError):
        pass
    subprocess.run(command, env=env, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, check=False)
    if not next_window:
        return
    try:
        state = snapshot(socket, session)
        ids = {w['id'] for group in state['groups'] for w in group['windows']}
        active = tmux(socket, 'display-message', '-p', '-c', tty, '#{session_name}|#{window_id}')
        if window not in ids and next_window in ids and active.startswith(session + '|'):
            tmux(socket, 'switch-client', '-c', tty, '-t', session + ':' + next_window)
    except (OSError, subprocess.SubprocessError, RuntimeError):
        pass


def configured_orders(text):
    # Tabby writes this YAML itself.  Read only group-level simple scalars;
    # names/paths are supplied separately as JSON by the running daemon.
    result = {}
    entry = None
    in_groups = False

    def store():
        if entry and entry.get('name') is not None and entry.get('order') is not None:
            result[entry['name']] = entry['order']

    for line in text.splitlines():
        if line == 'groups:':
            in_groups = True
            continue
        if in_groups and re.match(r'^[^ ]', line):
            store()
            break
        if not in_groups:
            continue
        new_group = line.startswith('    - ')
        if new_group:
            store()
            entry = {}
            line = '      ' + line[6:]
        if entry is None:
            continue
        match = re.match(r'^      (name|order):\s*(.*?)\s*$', line)
        if not match:
            continue
        key, value = match.groups()
        if key == 'order':
            try:
                entry[key] = int(value)
            except ValueError:
                pass
        elif value.startswith('"') and value.endswith('"'):
            try:
                entry[key] = json.loads(value)
            except ValueError:
                pass
        elif value.startswith("'") and value.endswith("'"):
            entry[key] = value[1:-1].replace("''", "'")
        else:
            entry[key] = value
    else:
        store()
    return result


def group_sort_key(name, paths, orders):
    path = paths.get(name, '')
    if not path or not os.path.isabs(path):
        return ((0, name),)
    path = os.path.normpath(path)
    dirs = {os.path.normpath(p): orders.get(g, 0)
            for g, p in paths.items() if p and os.path.isabs(p)}
    parts = Path(path).parts
    return tuple((dirs.get(os.path.join(*parts[:i + 1]), 0), part)
                 for i, part in enumerate(parts))


def parse_state(panes, options, project_tags=None, orders=None):
    opts = read_options(options)
    try:
        paths = json.loads(opts.get('@tabby_project_tag_keys', '{}'))
        if not isinstance(paths, dict):
            paths = {}
    except (TypeError, ValueError):
        paths = {}
    project_tags = project_tags if isinstance(project_tags, dict) else {}
    orders = orders or {}
    windows, sidebar = {}, None
    activity = {}
    for line in panes.splitlines():
        values = line.split(SEPARATOR)
        if len(values) != len(FIELDS):
            continue
        p = dict(zip(FIELDS, values))
        if p['window_name'].startswith('_tabby_'):
            continue
        if re.search(r'render (sidebar|window-header|pane-header)', p['pane_start_command']):
            if p['window_active'] == '1' and 'render sidebar ' in p['pane_start_command']:
                sidebar = {'pane': p['pane_id'], 'left': int(p['pane_left']), 'width': int(p['pane_width']),
                           'zoomed': p['window_zoomed_flag'] == '1'}
            continue
        wid = p['window_id']
        if wid in windows and p['pane_active'] != '1':
            continue
        activity[wid] = int(p['window_activity'] or '0')
        title = p['window_name']
        if p['@tabby_name_locked'] != '1' and p['pane_current_command'] not in ('bash', 'zsh', 'fish', 'sh'):
            title = p['pane_title'] or title
        group = 'Pinned' if p['@tabby_pinned'] == '1' else p['@tabby_group'] or 'Default'
        windows[wid] = {
            'id': wid, 'index': int(p['window_index']), 'title': title,
            'group': group, 'active': p['window_active'] == '1',
            'attention': p['@agent_attention'] == '1',
            'sleeping': p['@agent_sleeping'] == '1', 'tag': p['@slon_chat_tag'],
            'pane': p['pane_id'], 'cwd': p['pane_current_path'],
        }
    groups = defaultdict(list)
    for window in sorted(windows.values(), key=lambda w: w['index']):
        groups[window['group']].append(window)
    names = sorted(groups, key=lambda g: (0 if g == 'Pinned' else 1 if g == 'Default' else 2,
                                          group_sort_key(g, paths, orders)))
    result = []
    for name in names:
        path = paths.get(name, '')
        # Indent only underneath a project actually present in the sidebar.
        parents = [p for n, p in paths.items() if n in groups and n != name and
                   p and path and os.path.isabs(p) and os.path.isabs(path) and
                   os.path.commonpath((p, path)) == os.path.normpath(p) and
                   os.path.normpath(p) != os.path.normpath(path)]
        result.append({'name': name, 'path': path, 'depth': len(parents),
                       'collapsed': opts.get('@tabby_grp_collapsed_' + name.replace(' ', '_')) == '1',
                       'tag': project_tags.get(path, ''), 'windows': groups[name]})
    return {'groups': result, 'sidebar': sidebar, 'activity': activity,
            'preview': opts.get('@agent_preview') == '1',
            'device': opts.get('@slon_device', 'desktop')}


def snapshot(socket='agent-terminal', session='projects', config=None, state_dir=None):
    fmt = SEPARATOR.join('#{' + field + '}' for field in FIELDS)
    panes = tmux(socket, 'list-panes', '-s', '-t', '=' + session, '-F', fmt)
    options = tmux(socket, 'show-options', '-t', session)
    hidden = tmux(socket, 'show-options', '-gqv', '@agent_sidebar_hidden') == '1'
    tag_file = Path(state_dir or Path.home() / '.local/state/agent-terminal/tabby') / 'project-tags.json'
    try:
        tags = json.loads(tag_file.read_text())
    except (OSError, ValueError):
        tags = {}
    try:
        orders = configured_orders(Path(config or Path.home() / '.config/agent-terminal/tabby/config.yaml').read_text())
    except OSError:
        orders = {}
    state = parse_state(panes, options, tags, orders)
    windows = [window for group in state['groups'] for window in group['windows']]
    available = [window['id'] for window in windows]
    current = next((window['id'] for window in windows if window['active']), None)
    items, index = history.read(lambda *args: tmux(socket, *args), session, current, available)
    state['history'] = history.buttons(items, index, available)
    state['sidebar_hidden'] = hidden
    return state
