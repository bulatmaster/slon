#!/usr/bin/env python3
"""SLON's restricted SSH endpoint. No network listener and no shell RPC."""
import base64
import fcntl
import select
import termios
import tty as tty_module
import uuid
from contextlib import contextmanager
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
from urllib.request import Request, urlopen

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


def sync_graphical_environment():
    """Remote clients must not erase the desktop clipboard environment."""
    result = subprocess.run(['systemctl', '--user', 'show-environment'],
                            capture_output=True, text=True, timeout=5)
    if result.returncode:
        return
    for line in result.stdout.splitlines():
        key, _, value = line.partition('=')
        if key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'XDG_RUNTIME_DIR') and value:
            tmux('set-environment', '-t', SESSION, key, value)


def option(key, value=None):
    if value is None:
        return tmux('show-options', '-qv', '-t', SESSION, key)
    return tmux('set-option', '-t', SESSION, key, value)


@contextmanager
def control_lock():
    directory = Path.home() / '.cache/slon/control'
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = re.sub(r'[^a-zA-Z0-9_-]', '_', SOCKET + '-' + SESSION)
    with (directory / (name + '.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def control_state():
    owner = option('@slon_owner')
    device = option('@slon_device') or ('mobile' if owner else 'desktop')
    return dict(owner=owner, device=device, time=time.time())


def watch():
    # Independent control channel: never claims ownership or attaches a PTY.
    while True:
        print(json.dumps(control_state()), flush=True)
        time.sleep(.4)


def restore_layout():
    saved = json.loads(option('@slon_zoom') or '{}')
    for wid, zoom in saved.items():
        try:
            if tmux('display-message', '-p', '-t', wid, '#{window_zoomed_flag}') != zoom:
                tmux('resize-pane', '-Z', '-t', wid)
        except RuntimeError:
            pass
    option('@slon_zoom', '{}')


def claim_desktop(token):
    with control_lock():
        option('@slon_owner', token)
        option('@slon_device', 'desktop')
        mobile_tty = option('@slon_tty')
        if mobile_tty:
            try:
                tmux('detach-client', '-t', mobile_tty)
            except RuntimeError:
                pass
        option('@slon_tty', '')
        restore_layout()


def wait_for_desktop_reclaim():
    """Wait for a key or mouse press in the inactive desktop window."""
    previous = None
    pending = b''
    settings = termios.tcgetattr(0)
    try:
        tty_module.setcbreak(0)
        # A key meant for a detached agent must not interrupt this wrapper.
        cbreak = termios.tcgetattr(0)
        cbreak[3] &= ~termios.ISIG
        termios.tcsetattr(0, termios.TCSANOW, cbreak)
        # Report mouse presses using SGR coordinates, even outside the text.
        print('\033[?1000h\033[?1006h', end='', flush=True)
        while True:
            try:
                state = control_state()
                summary = [(r['group'], r['title']) for r in windows()]
                current = (state['device'], summary)
            except (RuntimeError, subprocess.TimeoutExpired):
                current = previous or ('unknown', [])
            if current != previous:
                print('\033[2J\033[H\033[90mSLON · Управление на другом устройстве\n'
                      'Щелчок или Enter — вернуть управление\n')
                for group, title in current[1]:
                    print(f'  {group} / {title}')
                print('\033[0m', end='', flush=True)
                previous = current
            ready, _, _ = select.select([0], [], [], .4)
            if not ready:
                continue
            key = os.read(0, 4096)
            if not key:
                return False
            if b'\r' in key or b'\n' in key:
                return True
            pending = (pending + key)[-128:]
            for press in re.finditer(rb'\x1b\[<(\d+);\d+;\d+M', pending):
                # 0–2 are mouse buttons. Modifier bits are allowed, wheel is not.
                if (int(press[1]) & ~28) in (0, 1, 2):
                    return True
    finally:
        print('\033[?1000l\033[?1006l', end='', flush=True)
        termios.tcsetattr(0, termios.TCSAFLUSH, settings)


def desktop():
    """Keep Alacritty open after mobile takeover until desktop input reclaims it."""
    token = 'desktop-' + uuid.uuid4().hex
    tty = os.ttyname(0)
    while True:
        claim_desktop(token)
        child = None
        with control_lock():
            if option('@slon_owner') == token:
                sync_graphical_environment()
                child = subprocess.Popen(['tmux', '-L', SOCKET, 'attach-session', '-E', '-d', '-t', '=' + SESSION])
        if child:
            try:
                restore_sidebar_after_attach(token, tty, child)
            except (RuntimeError, subprocess.TimeoutExpired):
                pass  # A sidebar failure shouldn't close the attached client.
            child.wait()
        with control_lock():
            if option('@slon_owner') == token:
                option('@slon_owner', '')
                option('@slon_device', 'idle')
                return child.returncode if child else 0
        if not wait_for_desktop_reclaim():
            return 0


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
    if request.get('action', 'list') == 'list':
        return _api(request)
    with control_lock():
        return _api(request)


def _api(request):
    action = request.get('action', 'list')
    rows = windows()
    if action == 'list':
        return dict(windows=rows, **control_state(), version=2)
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
        sync_graphical_environment()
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
    with control_lock():
        require_owner(request.get('token'))
        tmux('send-keys', '-t', row['pane'], 'C-v')
    return dict(ok=True)


def paste_upload(request, stream):
    """Queue the complete draft in its original pane before acknowledging it."""
    token = request.get('token')
    require_owner(token)
    size = request.get('size')
    if type(size) is not int or not 0 < size <= 256 * 1024:
        raise ValueError('Текст слишком длинный')
    data = stream.read(size)
    if len(data) != size:
        raise ValueError('Получен неполный текст')
    if any(ord(char) < 32 and char not in '\n\t' for char in data.decode('utf-8')):
        raise ValueError('Недопустимый символ в тексте')
    with control_lock():
        require_owner(token)
        row = next((r for r in windows() if r['id'] == request.get('id') and r['active']), None)
        if row is None:
            raise ValueError('Вкладка изменилась')
        name = 'slon-draft-' + uuid.uuid4().hex
        subprocess.run(['tmux', '-L', SOCKET, 'load-buffer', '-b', name, '-'],
                       input=data, capture_output=True, check=True, timeout=5)
        try:
            tmux('paste-buffer', '-p', '-d', '-b', name, '-t', row['pane'])
        except RuntimeError:
            tmux('delete-buffer', '-b', name)
            raise
    return dict(ok=True)


def transcribe_upload(request, stream):
    require_owner(request.get('token'))
    size = request.get('size')
    if type(size) is not int or not 8 < size <= 40 * 1024 * 1024:
        raise ValueError('Недопустимый размер записи')
    audio = stream.read(size)
    if len(audio) != size or audio[4:8] != b'ftyp':
        raise ValueError('Получена неполная или повреждённая запись')
    try:
        token = subprocess.run(
            [str(Path.home() / '.local/bin/vw'), 'get',
             'ASR API (asr.turbodesk.ru) — токен', '--stdout'],
            capture_output=True, text=True, check=True, timeout=12
        ).stdout.strip()
        if not token:
            raise ValueError('Пустой токен')
        call = Request('https://asr.turbodesk.ru/v1/transcribe', data=audio, headers={
            'Authorization': 'Bearer ' + token,
            'Content-Type': 'audio/mp4',
        })
        with urlopen(call, timeout=75) as response:
            transcript = json.load(response).get('text', '')
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise RuntimeError('Служба распознавания недоступна') from error
    if not isinstance(transcript, str) or not transcript.strip():
        raise ValueError('Речь в записи не распознана')
    return dict(text=transcript.strip())


def save_sidebar_width():
    # Tabby's daemon can adopt phone-constrained widths as its global target.
    # Keep the desktop preference across mobile-to-mobile takeovers as well.
    if not option('@slon_sidebar_width'):
        width = (tmux('show-options', '-gqv', '@tabby_sidebar_width_desktop') or
                 tmux('show-options', '-gqv', '@tabby_sidebar_width'))
        option('@slon_sidebar_width', width)


def restore_sidebar_width():
    width = option('@slon_sidebar_width')
    if width.isdigit() and int(width) > 0:
        tmux('set-option', '-g', '@tabby_sidebar_width', width)
        tmux('set-option', '-g', '@tabby_sidebar_width_desktop', width)
        for line in tmux('list-panes', '-s', '-t', '=' + SESSION,
                         '-F', '#{pane_id}|#{window_zoomed_flag}|#{pane_start_command}').splitlines():
            pane, zoom, command = line.split('|', 2)
            if zoom != '1' and 'render sidebar' in command:
                try:
                    tmux('resize-pane', '-t', pane, '-x', width)
                except RuntimeError:
                    pass  # Sidebar may have been removed during desktop takeover.
    option('@slon_sidebar_width', '')


def restore_sidebar_after_attach(token, tty, child):
    # Resize only after tmux has applied the desktop client's physical size.
    if not option('@slon_sidebar_width'):
        return
    deadline = time.monotonic() + 2
    while child.poll() is None and time.monotonic() < deadline:
        with control_lock():
            if option('@slon_owner') != token:
                return
            clients = tmux('list-clients', '-t', '=' + SESSION, '-F', '#{client_tty}').splitlines()
            if tty in clients:
                restore_sidebar_width()
                return
        time.sleep(.05)


def terminal(token):
    """The only client controlling the PTY. Detached clients' agents stay alive."""
    if not re.fullmatch(r'[a-zA-Z0-9-]{16,80}', token):
        raise ValueError('Некорректный идентификатор устройства')
    tty = os.ttyname(0)
    # A second mobile client inherits the original zoom state for eventual restoration.
    with control_lock():
        if option('@slon_device') != 'mobile':
            option('@slon_zoom', '{}')
            save_sidebar_width()
        option('@slon_owner', token)
        option('@slon_device', 'mobile')
        option('@slon_tty', tty)
    stopped = threading.Event()
    child = None

    def monitor():
        # attach -d first detaches the previous desktop/mobile display, not its jobs.
        time.sleep(.8)
        while not stopped.is_set():
            try:
                with control_lock():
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
        with control_lock():
            if option('@slon_owner') != token:
                return
            current = next((r for r in windows() if r['active']), None)
            if current:
                prepare_window(current)
            sync_graphical_environment()
            child = subprocess.Popen(['tmux', '-L', SOCKET, '-T', 'hyperlinks',
                                      'attach-session', '-E', '-d', '-t', '=' + SESSION])
        thread = threading.Thread(target=monitor, daemon=True)
        thread.start()
        child.wait()
    finally:
        stopped.set()
        if 'thread' in locals():
            thread.join(timeout=6)
        with control_lock():
            if option('@slon_owner') == token:
                option('@slon_owner', '')
                option('@slon_tty', '')
                option('@slon_device', 'desktop')
                restore_layout()
                if tmux('list-clients', '-t', '=' + SESSION):
                    restore_sidebar_width()


def main():
    # authorized_keys uses a forced command, so arbitrary SSH commands cannot run.
    args = shlex.split(os.environ.get('SSH_ORIGINAL_COMMAND', '')) or sys.argv[1:]
    if args == ['watch']:
        watch()
    elif args == ['desktop'] and not os.environ.get('SSH_ORIGINAL_COMMAND'):
        desktop()
    elif len(args) == 2 and args[0] == 'terminal':
        terminal(args[1])
    elif len(args) == 2 and args[0] in ('api', 'image', 'paste', 'speech') and len(args[1]) < 10000:
        try:
            request = json.loads(base64.urlsafe_b64decode(args[1]))
            if args[0] != 'api':
                signal.signal(signal.SIGALRM, lambda *_: (_ for _ in ()).throw(ValueError('Истекло время загрузки')))
                upload, timeout = {
                    'image': (image_upload, 90),
                    'paste': (paste_upload, 8),
                    'speech': (transcribe_upload, 100),
                }[args[0]]
                signal.alarm(timeout)
                result = dict(result=upload(request, sys.stdin.buffer))
                signal.alarm(0)
            else:
                result = dict(result=api(request))
        except (ValueError, RuntimeError, TypeError, OSError, subprocess.SubprocessError) as e:
            result = dict(error=str(e))
        print(json.dumps(result, ensure_ascii=False))
    else:
        raise SystemExit('SLON: command not permitted')


if __name__ == '__main__':
    main()
