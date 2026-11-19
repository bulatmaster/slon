#!/usr/bin/env python3
"""SLON's restricted SSH endpoint. No network listener and no shell RPC."""
import base64
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import threading
import time

SOCKET = os.environ.get('SLON_SOCKET', 'agent-terminal')
SESSION = os.environ.get('SLON_SESSION', 'projects')
FIELDS = ['window_id', 'window_name', 'window_active', '@tabby_group',
          '@tabby_appearance_key', '@agent_attention', '@agent_sleeping',
          '@tabby_name_locked', 'pane_id', 'pane_title', 'pane_current_command',
          'pane_current_path', 'pane_start_command', 'pane_active']


def tmux(*args):
    p = subprocess.run(['tmux', '-L', SOCKET, *args], capture_output=True,
                       text=True, timeout=5)
    if p.returncode:
        raise RuntimeError(p.stderr.strip() or 'tmux недоступен')
    return p.stdout.rstrip('\n')


def option(key, value=None):
    if value is None:
        return tmux('show-options', '-qv', '-t', SESSION, key)
    return tmux('set-option', '-t', SESSION, key, value)


def windows():
    fmt = '\x1f'.join('#{' + f + '}' for f in FIELDS)
    rows = {}
    for line in tmux('list-panes', '-s', '-t', '=' + SESSION, '-F', fmt).splitlines():
        parts = line.split('\x1f')
        if len(parts) != len(FIELDS):
            continue
        p = dict(zip(FIELDS, parts))
        if re.search(r'render (sidebar|window-header|pane-header)', p['pane_start_command']):
            continue
        wid = p['window_id']
        if p['window_name'].startswith('_tabby_'):
            continue
        if wid in rows and p['pane_active'] != '1':
            continue
        title = p['window_name']
        if p['@tabby_name_locked'] != '1' and p['pane_current_command'] not in ('bash', 'zsh', 'fish', 'sh'):
            title = p['pane_title'] or title
        rows[wid] = dict(id=wid, title=title, group=p['@tabby_group'] or 'Default',
                         path=p['@tabby_appearance_key'] or p['pane_current_path'],
                         cwd=p['pane_current_path'], pane=p['pane_id'],
                         active=p['window_active'] == '1', bell=p['@agent_attention'] == '1',
                         sleeping=p['@agent_sleeping'] == '1', manual=p['@tabby_name_locked'] == '1')
    return list(rows.values())


def prepare_window(row):
    """Hide terminal chrome before the mobile client can see this window."""
    wid = row['id']
    saved = json.loads(option('@slon_zoom') or '{}')
    zoom = tmux('display-message', '-p', '-t', wid, '#{window_zoomed_flag}')
    if wid not in saved:
        saved[wid] = zoom
        option('@slon_zoom', json.dumps(saved))
    # select-pane without -Z would reveal all panes again, even when already zoomed.
    tmux('select-pane', '-Z', '-t', row['pane'])
    if tmux('display-message', '-p', '-t', wid, '#{window_zoomed_flag}') != '1':
        tmux('resize-pane', '-Z', '-t', row['pane'])


def require_owner(token):
    if not token or option('@slon_owner') != token:
        raise ValueError('Управление на другом устройстве. Нажми «Подключиться».')


def api(request):
    action = request.get('action', 'list')
    rows = windows()
    if action == 'list':
        return dict(windows=rows, owner=option('@slon_owner'), version=1)
    require_owner(request.get('token'))
    row = next((r for r in rows if r['id'] == request.get('id')), None)
    if action not in ('new',) and row is None:
        raise ValueError('Вкладка уже закрыта')
    if action == 'select':
        prepare_window(row)
        tmux('select-window', '-t', row['id'])
    elif action == 'rename':
        name = str(request.get('name', '')).strip()
        if len(name) > 300 or any(ord(c) < 32 for c in name):
            raise ValueError('Некорректное название')
        tmux('set-option', '-w', '-t', row['id'], '@tabby_name_locked', '1' if name else '0')
        if name:
            tmux('rename-window', '-t', row['id'], name)
        else:
            tmux('rename-window', '-t', row['id'], tmux('display-message', '-p', '-t', row['pane'], '#{pane_title}'))
    elif action == 'close':
        if len(rows) <= 1:
            raise ValueError('Оставь хотя бы одну вкладку, чтобы сохранить сессию')
        for other in rows:
            if other['id'] != row['id']:
                prepare_window(other)
        tmux('kill-window', '-t', row['id'])
    elif action == 'new':
        cwd = row['cwd'] if row else str(Path.home())
        if not Path(cwd).is_dir():
            cwd = str(Path.home())
        wid = tmux('new-window', '-d', '-P', '-F', '#{window_id}', '-t', SESSION + ':', '-c', cwd)
        if row:
            tmux('set-option', '-w', '-t', wid, '@tabby_group', row['group'])
            tmux('set-option', '-w', '-t', wid, '@tabby_appearance_key', row['path'])
        created = next(r for r in windows() if r['id'] == wid)
        prepare_window(created)
        tmux('select-window', '-t', wid)
        return dict(id=wid)
    else:
        raise ValueError('Неизвестное действие')
    return dict(ok=True)



def image_upload(request, stream):
    """Read a bounded PNG over SSH stdin and deliver the usual agent paste key."""
    require_owner(request.get('token'))
    size = request.get('size')
    if type(size) is not int or not 0 < size <= 20 * 1024 * 1024:
        raise ValueError('Картинка должна быть не больше 20 МБ')
    row = next((r for r in windows() if r['id'] == request.get('id')), None)
    if row is None:
        raise ValueError('Вкладка уже закрыта')
    data = stream.read(size)
    if len(data) != size or not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('Не удалось получить PNG целиком')
    require_owner(request.get('token'))
    # SSH does not inherit the graphical session environment.
    env = os.environ.copy()
    env['XDG_RUNTIME_DIR'] = f'/run/user/{os.getuid()}'
    session_env = subprocess.run(['systemctl', '--user', 'show-environment'],
                                 capture_output=True, text=True, timeout=5)
    for line in session_env.stdout.splitlines():
        key, _, value = line.partition('=')
        if key in ('WAYLAND_DISPLAY', 'DISPLAY'):
            env[key] = value
    result = subprocess.run(['wl-copy', '--type', 'image/png'], input=data,
                            # wl-copy forks a long-lived clipboard owner. A PIPE inherited by
                            # that child makes communicate() wait until the clipboard changes.
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            env=env, timeout=10)
    if result.returncode:
        raise ValueError('Не удалось поместить изображение в буфер ноутбука')
    require_owner(request.get('token'))
    tmux('send-keys', '-t', row['pane'], 'C-v')
    return dict(ok=True)


def save_sidebar_width():
    # Tabby's daemon can adopt phone-constrained widths as its global target.
    # Keep the desktop preference across mobile-to-mobile takeovers as well.
    width = tmux('show-options', '-gqv', '@tabby_sidebar_width')
    option('@slon_sidebar_width', width)


def restore_sidebar_width():
    width = option('@slon_sidebar_width')
    if width.isdigit() and int(width) > 0:
        tmux('set-option', '-g', '@tabby_sidebar_width', width)
        for line in tmux('list-panes', '-s', '-t', '=' + SESSION,
                         '-F', '#{pane_id}|#{pane_start_command}').splitlines():
            pane, _, command = line.partition('|')
            if 'render sidebar' in command:
                try:
                    tmux('resize-pane', '-t', pane, '-x', width)
                except RuntimeError:
                    pass  # Sidebar may have been removed during desktop takeover.
    option('@slon_sidebar_width', '')


def terminal(token):
    """The only client controlling the PTY. Detached clients' agents stay alive."""
    if not re.fullmatch(r'[a-zA-Z0-9-]{16,80}', token):
        raise ValueError('Некорректный идентификатор устройства')
    tty = os.ttyname(0)
    # A second mobile client inherits the original zoom state for eventual restoration.
    if not option('@slon_owner'):
        option('@slon_zoom', '{}')
        save_sidebar_width()
    option('@slon_owner', token)
    option('@slon_tty', tty)
    stopped = threading.Event()
    child = None

    def monitor():
        # attach -d first detaches the previous desktop/mobile display, not its jobs.
        time.sleep(.8)
        while not stopped.is_set():
            try:
                if option('@slon_owner') != token:
                    return
                clients = tmux('list-clients', '-t', '=' + SESSION, '-F', '#{client_tty}').splitlines()
                if tty in clients and any(c != tty for c in clients):
                    tmux('detach-client', '-t', tty)
                    return
                current = next((r for r in windows() if r['active']), None)
                if current:
                    prepare_window(current)
            except (RuntimeError, ValueError):
                pass
            stopped.wait(.4)

    def stop(*_):
        if child and child.poll() is None:
            child.terminate()

    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, stop)
    try:
        current = next((r for r in windows() if r['active']), None)
        if current:
            prepare_window(current)
        child = subprocess.Popen(['tmux', '-L', SOCKET, 'attach-session', '-d', '-t', '=' + SESSION])
        thread = threading.Thread(target=monitor, daemon=True)
        thread.start()
        child.wait()
    finally:
        stopped.set()
        if 'thread' in locals():
            thread.join(timeout=6)
        if option('@slon_owner') == token:
            saved = json.loads(option('@slon_zoom') or '{}')
            option('@slon_owner', '')
            option('@slon_tty', '')
            for wid, zoom in saved.items():
                try:
                    if tmux('display-message', '-p', '-t', wid, '#{window_zoomed_flag}') != zoom:
                        tmux('resize-pane', '-Z', '-t', wid)
                except RuntimeError:
                    pass
            option('@slon_zoom', '{}')
            restore_sidebar_width()


def main():
    # authorized_keys uses a forced command, so arbitrary SSH commands cannot run.
    args = shlex.split(os.environ.get('SSH_ORIGINAL_COMMAND', '')) or sys.argv[1:]
    if len(args) == 2 and args[0] == 'terminal':
        terminal(args[1])
    elif len(args) == 2 and args[0] in ('api', 'image') and len(args[1]) < 10000:
        try:
            request = json.loads(base64.urlsafe_b64decode(args[1]))
            if args[0] == 'image':
                signal.signal(signal.SIGALRM, lambda *_: (_ for _ in ()).throw(ValueError('Истекло время загрузки')))
                signal.alarm(90)
                result = dict(result=image_upload(request, sys.stdin.buffer))
                signal.alarm(0)
            else:
                result = dict(result=api(request))
        except (ValueError, RuntimeError, TypeError, OSError, subprocess.TimeoutExpired) as e:
            result = dict(error=str(e))
        print(json.dumps(result, ensure_ascii=False))
    else:
        raise SystemExit('SLON: only terminal and api are permitted')


if __name__ == '__main__':
    main()
