#!/usr/bin/env python3
"""Search current session's terminals by agent title or project, without dependencies."""
import curses
import locale
from pathlib import Path
import shlex
import subprocess
import sys


def tmux(*args):
    return subprocess.check_output(['tmux', *args], text=True, timeout=5).strip()


def entries(session):
    fields = ['window_id', 'pane_id', 'pane_current_command', 'pane_current_path', 'pane_title', 'window_name', '@tabby_group', '@tabby_name_locked', 'pane_active']
    fmt = '\x1f'.join('#{' + f + '}' for f in fields)
    rows = {}
    for line in tmux('list-panes', '-s', '-t', session, '-F', fmt).splitlines():
        parts = line.split('\x1f')
        if len(parts) != len(fields):
            continue
        wid, pid, command, cwd, title, name, group, locked, active = parts
        if 'sidebar' in command or 'header' in command:
            continue
        if locked == '1':
            title = name
        elif command in ('codex', 'claude'):
            title = title.removesuffix(' | ' + Path(cwd).name)
        else:
            title = name or Path(cwd).name
        title = ' '.join(title.split())
        group = ' '.join(group.split()) or Path(cwd).name
        score = (command in ('codex', 'claude'), active == '1')
        if wid not in rows or score > rows[wid]['score']:
            rows[wid] = dict(window=wid, pane=pid, title=title, group=group, score=score)
    return list(rows.values())


def matching(rows, query):
    terms = query.casefold().split()
    return [r for r in rows if all(t in (r['title'] + ' ' + r['group']).casefold() for t in terms)]


def pick(screen, rows):
    curses.curs_set(1)
    screen.keypad(True)
    query, selected = '', 0
    while True:
        filtered = matching(rows, query) if query.strip() else []
        selected = min(selected, max(0, len(filtered)-1))
        height, width = screen.getmaxyx()
        screen.erase()
        def line(y, text, attr=0):
            if 0 <= y < height:
                try: screen.addnstr(y, 1, text, max(0, width-3), attr)
                except curses.error: pass
        line(0, 'Поиск вкладки', curses.A_BOLD)
        # Wide, padded input field; results appear only after typing.
        field_width = max(1, width-5)
        shown = query[-max(1, field_width-3):]
        line(2, '┌' + '─'*field_width + '┐')
        line(3, '│ ' + shown.ljust(max(1, field_width-1)) + '│', curses.A_BOLD)
        line(4, '└' + '─'*field_width + '┘')
        visible = max(1, height-8)
        start = max(0, selected-visible+1)
        for i, row in enumerate(filtered[start:start+visible], start):
            text = f"{row['title']}  [{row['group']}]"
            line(6+i-start, ('▶ ' if i==selected else '  ') + text, curses.A_REVERSE | curses.A_BOLD if i==selected else 0)
        if not filtered:
            line(6, 'Совпадений нет' if query.strip() else 'Введите название задачи или проекта', curses.A_DIM)
        line(height-1, '↑↓ выбрать · Enter открыть · Esc отмена', curses.A_DIM)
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
        chosen = curses.wrapper(pick, entries(session))
        if chosen:
            tmux('select-pane', '-t', chosen['pane'])
            tmux('switch-client', '-c', client, '-t', session+':'+chosen['window'])
    else:
        client = sys.argv[1]
        session = tmux('display-message', '-c', client, '-p', '#{session_id}')
        command = shlex.join([sys.executable, str(Path(__file__).resolve()), '--pick', client, session])
        tmux('display-popup', '-c', client, '-E', '-w', '85%', '-h', '14', command)

if __name__ == '__main__':
    main()
