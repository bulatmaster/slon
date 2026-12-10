#!/usr/bin/env python3
"""Search current session's terminals by agent title or project, without dependencies."""
import curses
import json
import locale
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
from navigation import reveal_group, recent, remember


def tmux(*args):
    return subprocess.check_output(['tmux', *args], text=True, timeout=5).strip()


def grok_session_title(title, shell_pid):
    """Session name Grok puts in the terminal title. See grok_title.go."""
    osc = _grok_title_from_osc(title)
    disk = _grok_title_from_process(shell_pid)
    if not osc:
        return disk
    if not disk:
        return osc
    for mark in ('…', '...'):
        if osc.endswith(mark):
            prefix = osc[:-len(mark)].rstrip(' .')
            if prefix and disk.startswith(prefix):
                return disk
    return osc


def _grok_title_from_osc(title):
    title = ' '.join((title or '').split())
    if not title or title == 'grok':
        return ''
    if title.endswith(' - grok'):
        title = title[:-len(' - grok')].strip()
    title = _strip_grok_chrome(title)
    if not title or _is_grok_status(title):
        return ''
    if ' - ' in title:
        name = title.split(' - ', 1)[1].strip()
        if not name or _is_grok_status(name):
            return ''
        return name
    return title


def _strip_grok_chrome(title):
    statuses = ('action required', 'approval required')
    while title:
        first = title[0]
        if _is_grok_spinner(first):
            rest = title[1:].strip()
            if rest.startswith('- '):
                title = rest[2:].strip()
                continue
            if not rest:
                return ''
        lower = title.lower()
        stripped = False
        for prefix in statuses:
            if lower.startswith(prefix):
                title = title[len(prefix):].strip()
                if title.startswith('- '):
                    title = title[2:].strip()
                stripped = True
                break
        if not stripped:
            break
    return title.strip()


def _is_grok_spinner(char):
    code = ord(char)
    return 0x2800 <= code <= 0x28FF or 0x25D0 <= code <= 0x25D3


def _is_grok_status(text):
    return text.strip().lower() in {
        'waiting for response…', 'waiting for response...', 'waiting for response',
        'working', 'thinking', 'compacting', 'action required', 'approval required',
    }


def _grok_title_from_process(shell_pid):
    try:
        pid = int(shell_pid)
    except (TypeError, ValueError):
        return ''
    if pid <= 0:
        return ''
    children = Path(f'/proc/{pid}/task/{pid}/children')
    pids = [pid]
    try:
        pids[1:] = [int(item) for item in children.read_text().split()]
    except (OSError, ValueError):
        pass
    for child in pids:
        try:
            if Path(f'/proc/{child}/comm').read_text().strip() != 'grok':
                continue
        except OSError:
            continue
        fd_dir = Path(f'/proc/{child}/fd')
        try:
            fds = list(fd_dir.iterdir())
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if '/.grok/sessions/' not in target or not target.endswith('/events.jsonl') or '/subagents/' in target:
                continue
            summary = Path(target).parent / 'summary.json'
            try:
                data = json.loads(summary.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            title = data.get('generated_title')
            if isinstance(title, str) and title.strip():
                return title.strip()
    return ''


def entries(session):
    fields = ['window_id', 'pane_id', 'pane_current_command', 'pane_current_path', 'pane_title', 'window_name', '@tabby_group', '@tabby_name_locked', 'pane_active', 'pane_pid', '@slon_chat_tag']
    fmt = '\x1f'.join('#{' + f + '}' for f in fields)
    rows = {}
    try:
        keys = json.loads(tmux('show-options', '-t', session, '-qv', '@tabby_project_tag_keys') or '{}')
        state = Path(os.environ.get('TABBY_STATE_DIR', Path.home() / '.local/state/agent-terminal/tabby'))
        tags = json.loads((state / 'project-tags.json').read_text(encoding='utf-8'))
        if not isinstance(keys, dict) or not isinstance(tags, dict):
            keys, tags = {}, {}
    except (OSError, ValueError, subprocess.SubprocessError):
        keys, tags = {}, {}
    for line in tmux('list-panes', '-s', '-t', session, '-F', fmt).splitlines():
        parts = line.split('\x1f')
        if len(parts) != len(fields):
            continue
        wid, pid, command, cwd, title, name, group, locked, active, shell_pid, chat_tag = parts
        if 'sidebar' in command or 'header' in command:
            continue
        if locked == '1':
            title = name
        elif command in ('codex', 'claude'):
            title = title.removesuffix(' | ' + Path(cwd).name)
        elif command == 'grok':
            title = grok_session_title(title, shell_pid) or name or Path(cwd).name
        else:
            title = name or Path(cwd).name
        title = ' '.join(title.split())
        group = ' '.join(group.split()) or Path(cwd).name
        score = (command in ('codex', 'claude'), active == '1')
        if wid not in rows or score > rows[wid]['score']:
            rows[wid] = dict(window=wid, pane=pid, title=title, group=group, score=score,
                             chat_tag=chat_tag, project_tag=tags.get(keys.get(group, ''), ''))
    return list(rows.values())


def matching(rows, query):
    terms = query.casefold().split()
    return [r for r in rows if all(t in (r['title'] + ' ' + r['group']).casefold() for t in terms)]


def pick(screen, rows, preview):
    curses.curs_set(1)
    # A standalone Escape should dismiss the picker promptly; ncurses otherwise
    # waits up to a second for a possible function-key sequence.
    curses.set_escdelay(50)
    screen.keypad(True)
    colors = {}
    try:
        if curses.has_colors():
            curses.start_color()
            curses.use_default_colors()
            palette = (('red', 203, curses.COLOR_RED), ('orange', 214, curses.COLOR_YELLOW),
                       ('yellow', 220, curses.COLOR_YELLOW), ('green', 40, curses.COLOR_GREEN),
                       ('blue', 33, curses.COLOR_BLUE), ('purple', 141, curses.COLOR_MAGENTA),
                       ('gray', 248, curses.COLOR_WHITE))
            for pair, (name, extended, basic) in enumerate(palette, 1):
                curses.init_pair(pair, extended if curses.COLORS >= 256 else basic, -1)
                colors[name] = curses.color_pair(pair) | curses.A_BOLD
    except curses.error:
        colors = {}
    query, selected, start = '', 0, 0
    previous = None
    while True:
        filtered = matching(rows, query)
        if filtered:
            selected = min(selected, len(filtered)-1)
            if filtered[selected]['window'] != previous:
                preview(filtered[selected])
                previous = filtered[selected]['window']
        selected = min(selected, max(0, len(filtered)-1))
        height, width = screen.getmaxyx()
        screen.erase()
        def line(y, text, attr=0):
            if 0 <= y < height:
                try: screen.addnstr(y, 1, text, max(0, width-3), attr)
                except curses.error: pass
        line(0, 'Недавние вкладки — начните вводить для поиска', curses.A_BOLD)
        # Wide input with recent tabs immediately visible below.
        field_width = max(1, width-5)
        shown = query[-max(1, field_width-3):]
        line(2, '┌' + '─'*field_width + '┐')
        line(3, '│ ' + shown.ljust(max(1, field_width-1)) + '│', curses.A_BOLD)
        line(4, '└' + '─'*field_width + '┘')
        # Reserve a line on each side of the results for hidden-item counts.
        # The popup is shorter on small terminals, so shrink the list to fit.
        show_counts = height >= 10
        result_top = 7 if show_counts else 6
        visible = min(12, max(1, height - 9)) if show_counts else max(0, height - 7)
        start = min(start, max(0, len(filtered) - visible))
        if visible and selected < start:
            start = selected
        elif visible and selected >= start + visible:
            start = selected - visible + 1
        if show_counts and start:
            line(6, f'… ещё выше: {start}', curses.A_DIM)
        for i, row in enumerate(filtered[start:start+visible], start):
            y = result_top+i-start
            selected_attr = curses.A_REVERSE | curses.A_BOLD if i == selected else 0
            # Draw the dots separately so selected rows retain their tag colors.
            x = 1
            for text, attr in ((('▶ ' if i == selected else '  '), selected_attr),
                    (('● ' if row.get('chat_tag') in colors else ''), colors.get(row.get('chat_tag'), 0)),
                    (row['title'] + '  [', selected_attr),
                    (('● ' if row.get('project_tag') in colors else ''), colors.get(row.get('project_tag'), 0)),
                    (row['group'] + ']', selected_attr)):
                if not text or x >= width - 2:
                    continue
                try:
                    screen.addnstr(y, x, text, width - 2 - x, attr)
                    x = screen.getyx()[1]
                except curses.error:
                    break
        below = len(filtered) - start - min(visible, len(filtered) - start)
        if show_counts and below:
            line(result_top + visible, f'… ещё ниже: {below}', curses.A_DIM)
        if not filtered:
            line(result_top, 'Совпадений нет' if query.strip() else 'Введите название задачи или проекта', curses.A_DIM)
        line(height-1, '↑↓ предпросмотр · Enter оставить · Esc вернуться', curses.A_DIM)
        try: screen.move(3, min(width-3, 3+len(shown)))
        except curses.error: pass
        screen.refresh()
        try: key = screen.get_wch()
        except curses.error: continue
        if key in ('\x1b', '\x03'): return None
        if key in ('\n', '\r', curses.KEY_ENTER): return filtered[selected] if filtered else None
        if key in (curses.KEY_UP, '\x10'): selected = max(0, selected-1)
        elif key in (curses.KEY_DOWN, '\x0e', '\t'): selected = min(max(0,len(filtered)-1), selected+1)
        elif key in (curses.KEY_BACKSPACE, '\x7f', '\b'): query, selected = query[:-1], 0
        elif key == '\x15': query, selected = '', 0
        elif isinstance(key, str) and key.isprintable(): query, selected = query+key, 0


def main():
    locale.setlocale(locale.LC_ALL, '')
    if sys.argv[1] == '--pick':
        client, session = sys.argv[2:4]
        original = tmux('display-message', '-c', client, '-p', '#{window_id}')
        original_pane = tmux('display-message', '-c', client, '-p', '#{pane_id}')
        remember(session, original)
        history = recent(session)
        rows = entries(session)
        rows.sort(key=lambda r: history.index(r['window']) if r['window'] in history else len(history))
        tmux('set-option', '-t', session, '@agent_preview', '1')
        # Invalidate any acknowledgement timer already running on entry.
        tmux('set-option', '-t', session, '@agent_view_token', 'preview')
        chosen = None
        def preview(row):
            try:
                tmux('select-pane', '-t', row['pane'])
                tmux('switch-client', '-c', client, '-t', session+':'+row['window'])
            except subprocess.CalledProcessError:
                pass  # A tab can close while the picker is open.
        def cancel_preview(signum, frame):
            raise KeyboardInterrupt
        signal.signal(signal.SIGHUP, cancel_preview)
        signal.signal(signal.SIGTERM, cancel_preview)
        try:
            chosen = curses.wrapper(pick, rows, preview)
        except KeyboardInterrupt:
            chosen = None
        finally:
            if chosen:
                try:
                    reveal_group(chosen['group'])
                    preview(chosen)
                except subprocess.SubprocessError:
                    chosen = None
            if not chosen:
                try:
                    tmux('select-pane', '-t', original_pane)
                    tmux('switch-client', '-c', client, '-t', session+':'+original)
                except subprocess.CalledProcessError:
                    pass
            tmux('set-option', '-t', session, '-u', '@agent_preview')
            target = chosen['window'] if chosen else original
            remember(session, target)
            subprocess.run([sys.executable, str(Path(__file__).with_name('ack-notification.py')), session, target], check=False)

    else:
        client = sys.argv[1]
        session = tmux('display-message', '-c', client, '-p', '#{session_id}')
        command = shlex.join([sys.executable, str(Path(__file__).resolve()), '--pick', client, session])
        # display-popup runs until the user closes it; it must not use tmux()'s
        # five-second timeout, or run-shell reports an error over the tab.
        try:
            height = int(tmux('display-message', '-c', client, '-p', '#{client_height}'))
            popup_height = str(max(3, min(23, height)))
            subprocess.run(['tmux', 'display-popup', '-c', client, '-E', '-w', '85%',
                            '-h', popup_height, command], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=False)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass  # The client may have disconnected before the popup opened.

if __name__ == '__main__':
    main()
