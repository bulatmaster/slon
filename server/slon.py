#!/usr/bin/env python3
"""SLON's restricted SSH endpoint. No network listener and no shell RPC."""
import base64
import fcntl
import hashlib
import uuid
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import visit_history as history
from chat_activity import codex_activity
from notify import session_title
from terminal_activity import terminal_activity
from session_auth import authorized as ssh_session_authorized
from session_auth import authenticated_device
from local_route import local_route

SOCKET = os.environ.get('SLON_SOCKET', 'agent-terminal')
SESSION = os.environ.get('SLON_SESSION', 'projects')
PROJECT_TAGS_PATH = Path(os.environ.get(
    'TABBY_STATE_DIR', Path.home() / '.local/state/agent-terminal/tabby',
)) / 'project-tags.json'
TAG_IDS = {'red', 'orange', 'yellow', 'green', 'blue', 'purple', 'gray'}
FIELDS = ['window_id', 'window_name', 'window_active', '@tabby_group',
          '@tabby_appearance_key', '@agent_attention', '@agent_sleeping',
          '@tabby_name_locked', '@slon_chat_tag', 'pane_id', 'pane_title', 'pane_current_command',
          'pane_current_path', 'pane_start_command', 'pane_active', '@slon_input_activity',
          'pane_width', 'pane_height']


def tmux(*args):
    p = subprocess.run(['tmux', '-L', SOCKET, *args], capture_output=True,
                       text=True, timeout=5)
    if p.returncode:
        raise RuntimeError(p.stderr.strip() or 'tmux недоступен')
    return p.stdout.rstrip('\n')


def cleanup_legacy_hooks():
    """Remove only the obsolete SLON TUI attach/detach hooks."""
    pattern = re.compile(
        r'^(client-(?:attached|detached)\[\d+\]) run-shell(?: -b)? '
        r'"(?:/usr/bin/python3|python3) [^"\n]*/desktop/gui/tui_policy\.py '
        r'(?:attached|detached) #\{client_tty\}"$'
    )
    for scope in (('-g',), ('-t', SESSION)):
        try:
            hooks = tmux('show-hooks', *scope).splitlines()
        except RuntimeError:
            continue
        for line in hooks:
            match = pattern.fullmatch(line)
            if match:
                try:
                    tmux('set-hook', '-u', *scope, match.group(1))
                except RuntimeError:
                    pass


def sync_graphical_environment():
    """Remote clients must not erase the desktop clipboard environment."""
    try:
        result = subprocess.run(['systemctl', '--user', 'show-environment'],
                                capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return
    if result.returncode:
        return
    for line in result.stdout.splitlines():
        key, _, value = line.partition('=')
        if key in ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'XDG_RUNTIME_DIR',
                   'DBUS_SESSION_BUS_ADDRESS', 'XDG_CURRENT_DESKTOP', 'XDG_SESSION_TYPE',
                   'XDG_SESSION_DESKTOP') and value:
            tmux('set-environment', '-t', SESSION, key, value)


def ensure_tmux_session():
    """Start the installed workspace once, including for a phone after boot."""
    runtime = Path.home() / '.local/opt/slon-flutter/runtime'
    installed = runtime / 'desktop/tmux.conf'
    if installed.is_file():
        os.environ.setdefault('SLON_TMUX_CONFIG', str(installed))
        os.environ.setdefault('TABBY_CONFIG_DIR', str(runtime / 'config/tabby'))
        os.environ.setdefault('TABBY_RUNTIME_PREFIX', 'agent-terminal-')
        os.environ.setdefault('TABBY_STATE_DIR', str(Path.home() / '.local/state/agent-terminal/tabby'))
    directory = Path.home() / '.cache/slon/control'
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = re.sub(r'[^a-zA-Z0-9_-]', '_', SOCKET + '-' + SESSION)
    with (directory / (name + '-startup.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        exists = subprocess.run(['tmux', '-L', SOCKET, 'has-session', '-t', '=' + SESSION],
                                capture_output=True, timeout=5)
        if exists.returncode:
            config = Path(os.environ.get('SLON_TMUX_CONFIG',
                                        Path.home() / '.config/agent-terminal/tmux.conf'))
            arguments = ['-f', str(config)] if config.is_file() else []
            tmux(*arguments, 'new-session', '-d', '-s', SESSION, '-c', str(Path.home()))
            tmux('set-option', '-w', '-t', '=' + SESSION + ':', '@slon_input_activity', str(time.time()))
    start_activity_observer(directory)


def start_activity_observer(directory):
    """Keep activity timestamps current even without an attached client."""
    name = hashlib.sha256((SOCKET + '\0' + SESSION).encode()).hexdigest()
    fd = None
    try:
        fd = os.open(directory / ('activity-' + name + '.lock'), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        env = os.environ.copy()
        env.pop('SSH_ORIGINAL_COMMAND', None)
        subprocess.Popen([sys.executable, str(Path(__file__).with_name('activity_observer.py')), str(fd)],
                         env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, pass_fds=(fd,))
    except (OSError, ValueError):
        # Activity tracking is optional and must not prevent access to tmux.
        pass
    finally:
        if fd is not None:
            os.close(fd)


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
    while ssh_session_authorized():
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


def activity_instance():
    """Identify the tmux server and session behind cached pane snapshots."""
    return tmux('display-message', '-p', '-t', '=' + SESSION,
                '#{pid}:#{session_id}:#{session_created}')


def windows(include_activity=True, include_panes=False):
    fmt = '\x1f'.join('#{' + f + '}' for f in FIELDS)
    rows = {}
    activity_panes = {}
    pane_sizes = {}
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
        activity_panes.setdefault(wid, []).append(p['pane_id'])
        pane_sizes[p['pane_id']] = p['pane_width'] + 'x' + p['pane_height']
        if wid in rows and p['pane_active'] != '1':
            continue
        marker, title = session_title(p['pane_current_command'], p['pane_title'],
                                      p['window_name'], p['@tabby_name_locked'])
        rows[wid] = dict(id=wid, title=title, group=p['@tabby_group'] or 'Default',
                         path=p['@tabby_appearance_key'] or p['pane_current_path'],
                         cwd=p['pane_current_path'], pane=p['pane_id'],
                         active=p['window_active'] == '1', bell=p['@agent_attention'] == '1',
                         sleeping=p['@agent_sleeping'] == '1', manual=p['@tabby_name_locked'] == '1',
                         chatTag=p['@slon_chat_tag'], command=p['pane_current_command'],
                         paneTitle=p['pane_title'], inputActivity=p['@slon_input_activity'])
        if marker:
            rows[wid]['titleMarker'] = marker
    result = list(rows.values())
    activity, output_activity = {}, {}
    if include_activity:
        try:
            activity = codex_activity(result)
        except Exception:
            # Codex's private history format can change independently of SLON.
            pass
        try:
            output_activity = terminal_activity(
                [dict(id=row['id'], pane=pane, size=pane_sizes[pane])
                 for row in result for pane in activity_panes[row['id']]],
                tmux, SOCKET, SESSION, instance=activity_instance())
        except Exception:
            pass
    for row in result:
        input_activity = row['inputActivity']
        codex_time = activity.get(row['id'], 0)
        output_time = output_activity.get(row['id'], 0)
        # Full-screen redraws can look like new lines in every background chat.
        # Prefer actual messages when they cover the whole window. Other panes
        # and unidentified programs still need the terminal output fallback.
        if isinstance(codex_time, int) and codex_time > 0 and len(activity_panes[row['id']]) == 1:
            output_time = 0
        try:
            input_time = float(input_activity)
            if not math.isfinite(input_time) or not 0 < input_time <= 253402300799:
                input_time = 0
        except (ValueError, TypeError, OverflowError):
            input_time = 0
        row['lastActivity'] = max(codex_time if isinstance(codex_time, int) else 0,
                                  output_time if isinstance(output_time, int) else 0,
                                  input_time)
        if include_panes:
            row['activityPanes'] = activity_panes[row['id']]
            row['activityPaneSizes'] = {pane: pane_sizes[pane] for pane in row['activityPanes']}
        del row['command'], row['paneTitle'], row['inputActivity']
    return result


def group_default_windows(rows):
    """Use the active pane's directory for windows without a Tabby project."""
    projects = {row['group'] for row in rows if row['group'] != 'Default'}
    folders = {}
    pending = []
    for row in rows:
        if row['group'] == 'Default' and os.path.isabs(row['cwd']):
            path = os.path.normpath(row['cwd'])
            name = os.path.basename(path) or path
            folders.setdefault(name, set()).add(path)
            row['path'] = path
            pending.append((row, name))
    for row, name in pending:
        row['group'] = row['path'] if len(folders[name]) > 1 or name in projects else name


def read_project_tags():
    try:
        tags = json.loads(PROJECT_TAGS_PATH.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    if tags is None:
        return {}
    if not isinstance(tags, dict) or not all(isinstance(tag, str) for tag in tags.values()):
        raise ValueError('Файл меток проектов повреждён')
    return tags


def set_project_tag(key, tag):
    if not key or not os.path.isabs(key) or not isinstance(tag, str) or (tag and tag not in TAG_IDS):
        raise ValueError('Недопустимый проект или цвет метки')
    directory = PROJECT_TAGS_PATH.parent
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Tabby uses the same lock. Each writer modifies the latest saved copy.
    with PROJECT_TAGS_PATH.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        tags = read_project_tags()
        if tags.get(key, '') == tag:
            return
        if tag:
            tags[key] = tag
        else:
            tags.pop(key, None)
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory,
                                         prefix='.project-tags-', delete=False) as output:
            temp = Path(output.name)
            try:
                json.dump(tags, output, ensure_ascii=False)
                output.close()
                temp.replace(PROJECT_TAGS_PATH)
            finally:
                temp.unlink(missing_ok=True)


def prepare_window(row):
    """Hide terminal chrome before the mobile client can see this window."""
    wid = row['id']
    saved = json.loads(option('@slon_zoom') or '{}')
    zoom, count, active = tmux('display-message', '-p', '-t', row['pane'],
                               '#{window_zoomed_flag} #{window_panes} #{pane_active}').split()
    # Polling used to force a full redraw every 400 ms even in a single pane.
    # This can cancel a selection in the outer terminal.
    if count == '1' or (active == '1' and zoom == '1'):
        return
    if wid not in saved:
        saved[wid] = zoom
        option('@slon_zoom', json.dumps(saved))
    # select-pane without -Z would reveal all panes again, even when already zoomed.
    if active != '1':
        tmux('select-pane', '-Z', '-t', row['pane'])
    if zoom != '1':
        tmux('resize-pane', '-Z', '-t', row['pane'])


def require_owner(token):
    if not token or option('@slon_owner') != token:
        raise ValueError('Управление на другом устройстве. Нажми «Подключиться».')


def cancel_picker_preview():
    """Restore an abandoned SLON preview, without disturbing other pickers."""
    if not option('@slon_preview_owner'):
        return
    original = option('@slon_preview_original')
    rows = windows(include_activity=False)
    row = next((item for item in rows if item['id'] == original), None)
    if row:
        try:
            prepare_window(row)
            tmux('select-window', '-t', row['id'])
        except RuntimeError:
            pass  # The original window may have closed during the handover.
    option('@slon_preview_owner', '')
    option('@slon_preview_original', '')
    option('@agent_preview', '')


HISTORY_ACTIONS = {'history-back': -1, 'history-forward': 1}


def history_move(rows, direction, prepare):
    by_id = {row['id']: row for row in rows}
    current = next((row['id'] for row in rows if row['active']), None)
    history.move(tmux, SESSION, current, by_id, direction, lambda wid: prepare(by_id[wid]))


def api(request):
    if request.get('action', 'list') in ('list', 'project-tag', 'sleep', 'wake'):
        return _api(request)
    with control_lock():
        return _api(request)


def _api(request):
    action = request.get('action', 'list')
    if action == 'project-tag':
        group = request.get('name')
        if not isinstance(group, str):
            raise ValueError('Проект недоступен')
        keys = json.loads(option('@tabby_project_tag_keys') or '{}')
        set_project_tag(keys.get(group), request.get('tag'))
        return dict(ok=True)
    rows = windows(include_activity=action == 'list')
    if action == 'list':
        keys = json.loads(option('@tabby_project_tag_keys') or '{}')
        try:
            tags = read_project_tags() if keys else {}
        except (ValueError, OSError):
            tags = {}
        for row in rows:
            key = keys.get(row['group'])
            if isinstance(key, str) and os.path.isabs(key):
                row['path'] = os.path.normpath(key)
            row['tag'] = tags.get(key, '')
            row['canTag'] = bool(key and os.path.isabs(key))
        # A folder can share a name with an unrelated, inactive tagged project.
        group_default_windows(rows)
        available = [row['id'] for row in rows]
        current = next((row['id'] for row in rows if row['active']), None)
        items, index = history.read(tmux, SESSION, current, available)
        try:
            recent = json.loads(option('@agent_recent_windows') or '[]')
            if not isinstance(recent, list):
                recent = []
        except ValueError:
            recent = []
        recent = list(dict.fromkeys([wid for wid in recent if isinstance(wid, str) and wid in available]
                                    + list(reversed(items[:index + 1]))))
        response = dict(windows=rows, history=history.buttons(items, index, available),
                    recent=recent,
                    **control_state(), version=2)
        if os.environ.get('SSH_USER_AUTH'):
            try:
                from devices import DeviceRegistry
                device = authenticated_device(DeviceRegistry(Path.home() / '.local/state/slon/devices.json'))
                if device:
                    route = device.get('public_route')
                    if isinstance(route, dict):
                        response['phoneRoute'] = route
                    local = local_route()
                    if local is not None:
                        response['phoneLocal'] = local
            except (OSError, ValueError, TypeError, KeyError):
                pass
        return response
    row = next((r for r in rows if r['id'] == request.get('id')), None)
    if action in ('sleep', 'wake'):
        if row is None:
            raise ValueError('Вкладка уже закрыта')
        socket = tmux('display-message', '-p', '#{socket_path}')
        server_pid = tmux('display-message', '-p', '#{pid}')
        env = dict(os.environ, TMUX=f'{socket},{server_pid},0')
        script = Path(__file__).resolve().parent / 'memory.py'
        result = subprocess.run([sys.executable, str(script), action, row['id']],
                                env=env, capture_output=True, text=True, timeout=180)
        if result.returncode:
            raise ValueError(result.stderr.strip() or 'Не удалось изменить состояние вкладки')
        return dict(ok=True)
    if action == 'chat-tag':
        if row is None:
            raise ValueError('Вкладка уже закрыта')
        tag = request.get('tag')
        if not isinstance(tag, str) or (tag and tag not in TAG_IDS):
            raise ValueError('Недопустимый цвет метки')
        target = ('set-option', '-w', '-t', row['id'])
        if tag:
            tmux(*target, '@slon_chat_tag', tag)
        else:
            tmux(*target, '-u', '@slon_chat_tag')
        return dict(ok=True)
    require_owner(request.get('token'))
    if action == 'input-activity':
        if row is None:
            raise ValueError('Вкладка уже закрыта')
        tmux('set-option', '-w', '-t', row['id'], '@slon_input_activity', str(time.time()))
        return dict(ok=True)
    if action == 'preview-start':
        if option('@agent_preview') == '1':
            raise ValueError('Поиск вкладок уже открыт')
        current = next((item['id'] for item in rows if item['active']), '')
        option('@slon_preview_owner', request['token'])
        option('@slon_preview_original', current)
        option('@agent_preview', '1')
        option('@agent_view_token', 'preview')
        return dict(ok=True)
    if action in ('preview-select', 'preview-end'):
        if option('@slon_preview_owner') != request.get('token'):
            raise ValueError('Предпросмотр уже закрыт')
        original = option('@slon_preview_original')
        target = request.get('id') if action == 'preview-select' or request.get('name') == 'commit' else original
        preview = next((item for item in rows if item['id'] == target), None)
        if preview:
            prepare_window(preview)
            tmux('select-window', '-t', preview['id'])
        elif action == 'preview-select':
            raise ValueError('Вкладка уже закрыта')
        if action == 'preview-end':
            option('@slon_preview_owner', '')
            option('@slon_preview_original', '')
            option('@agent_preview', '')
            if preview and target != original and request.get('name') == 'commit':
                available = [item['id'] for item in rows]
                history.observe(tmux, SESSION, target, available)
                try:
                    recent = json.loads(option('@agent_recent_windows') or '[]')
                    if not isinstance(recent, list):
                        recent = []
                except ValueError:
                    recent = []
                recent = [target] + [wid for wid in recent if isinstance(wid, str) and wid != target and wid in available]
                option('@agent_recent_windows', json.dumps(recent[:100]))
        return dict(ok=True)
    if action in HISTORY_ACTIONS:
        history_move(rows, HISTORY_ACTIONS[action], prepare_window)
        return dict(ok=True)
    if action not in ('new',) and row is None:
        raise ValueError('Вкладка уже закрыта')
    if action == 'select':
        available = [item['id'] for item in rows]
        current = next((item['id'] for item in rows if item['active']), None)
        history.observe(tmux, SESSION, current, available)
        prepare_window(row)
        tmux('select-window', '-t', row['id'])
        history.observe(tmux, SESSION, row['id'], available)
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
        if row['active']:
            index = rows.index(row)
            target = next((candidate for candidate in rows if candidate['id'] == request.get('name') and candidate['id'] != row['id']), None)
            if target is None:
                target = rows[index + 1] if index + 1 < len(rows) else rows[index - 1]
            prepare_window(target)
            tmux('select-window', '-t', target['id'])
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
        created = next(r for r in windows(False) if r['id'] == wid)
        prepare_window(created)
        tmux('select-window', '-t', wid)
        tmux('set-option', '-w', '-t', wid, '@slon_input_activity', str(time.time()))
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
    row = next((r for r in windows(False) if r['id'] == request.get('id')), None)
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
        if key in ('WAYLAND_DISPLAY', 'DISPLAY', 'XAUTHORITY', 'XDG_SESSION_TYPE'):
            env[key] = value
    if env.get('DISPLAY') and (not env.get('WAYLAND_DISPLAY') or env.get('XDG_SESSION_TYPE') == 'x11'):
        command = ['xclip', '-selection', 'clipboard', '-t', 'image/png', '-i']
    else:
        command = ['wl-copy', '--type', 'image/png']
    # Clipboard owners fork and must not inherit SSH output descriptors.
    result = subprocess.run(command, input=data, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, env=env, timeout=10)
    if result.returncode:
        raise ValueError('Не удалось поместить изображение в буфер компьютера')
    with control_lock():
        require_owner(request.get('token'))
        tmux('send-keys', '-t', row['pane'], 'C-v')
        tmux('set-option', '-w', '-t', row['id'], '@slon_input_activity', str(time.time()))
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
        row = next((r for r in windows(False) if r['id'] == request.get('id') and r['active']), None)
        if row is None:
            raise ValueError('Вкладка изменилась')
        name = 'slon-draft-' + uuid.uuid4().hex
        subprocess.run(['tmux', '-L', SOCKET, 'load-buffer', '-b', name, '-'],
                       input=data, capture_output=True, check=True, timeout=5)
        try:
            tmux('paste-buffer', '-p', '-d', '-b', name, '-t', row['pane'])
            tmux('set-option', '-w', '-t', row['id'], '@slon_input_activity', str(time.time()))
        except RuntimeError:
            tmux('delete-buffer', '-b', name)
            raise
    return dict(ok=True)


def _recognize_dictate(audio):
    """Use exactly the desktop recognizer, without hotkeys or clipboard effects."""
    executable = Path(__file__).resolve().with_name('speech.py')
    if not executable.is_file():
        raise RuntimeError('Не найден модуль диктовки SLON')
    with tempfile.TemporaryDirectory(prefix='slon-speech-') as directory:
        recording = Path(directory) / 'recording.m4a'
        recording.write_bytes(audio)
        process = subprocess.Popen(
            [str(executable), 'transcribe', str(recording)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True,
            env=dict(os.environ, TMPDIR=directory),
        )
        try:
            output, errors = process.communicate(timeout=95)
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(
                'Распознавание заняло больше 95 секунд. '
                'Попробуй запись короче или настрой облако на ноутбуке'
            ) from error
        finally:
            # Also runs when the SSH upload deadline fires. Kill the complete
            # job, including curl/ffmpeg/whisper, without touching desktop jobs.
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
        if process.returncode:
            # The recognizer prints safe, actionable messages, never credentials.
            detail = errors.strip().splitlines()[-1] if errors.strip() else ''
            raise RuntimeError(detail or 'Диктовалка ноутбука не распознала запись')
        return output


def transcribe_upload(request, stream):
    require_owner(request.get('token'))
    size = request.get('size')
    if type(size) is not int or not 8 < size <= 40 * 1024 * 1024:
        raise ValueError('Недопустимый размер записи')
    audio = stream.read(size)
    if len(audio) != size or audio[4:8] != b'ftyp':
        raise ValueError('Получена неполная или повреждённая запись')
    transcript = _recognize_dictate(audio)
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


def terminal(token, device="mobile"):
    """The only client controlling the PTY. Detached clients' agents stay alive."""
    if not re.fullmatch(r'[a-zA-Z0-9-]{16,80}', token):
        raise ValueError('Некорректный идентификатор устройства')
    tty = os.ttyname(0)
    # A second mobile client inherits the original zoom state for eventual restoration.
    with control_lock():
        cancel_picker_preview()
        if option('@slon_device') != 'mobile':
            option('@slon_zoom', '{}')
            save_sidebar_width()
        option('@slon_owner', token)
        option('@slon_device', device)
        option('@slon_tty', tty)
    stopped = threading.Event()
    child = None

    def monitor():
        # attach -d first detaches the previous desktop/mobile display, not its jobs.
        time.sleep(.8)
        while not stopped.is_set():
            if not ssh_session_authorized():
                stop()
                return
            try:
                with control_lock():
                    if option('@slon_owner') != token:
                        return
                    clients = tmux('list-clients', '-t', '=' + SESSION, '-F', '#{client_tty}').splitlines()
                    if tty in clients and any(c != tty for c in clients):
                        tmux('detach-client', '-t', tty)
                        return
                    current = next((r for r in windows(False) if r['active']), None)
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
            current = next((r for r in windows(False) if r['active']), None)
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
                cancel_picker_preview()
                option('@slon_owner', '')
                option('@slon_tty', '')
                option('@slon_device', 'desktop')
                restore_layout()
                if tmux('list-clients', '-t', '=' + SESSION):
                    restore_sidebar_width()


def main():
    # authorized_keys uses a forced command, so arbitrary SSH commands cannot run.
    if not ssh_session_authorized():
        raise SystemExit('SLON: SSH access revoked')
    args = shlex.split(os.environ.get('SSH_ORIGINAL_COMMAND', '')) or sys.argv[1:]
    remote = bool(os.environ.get('SSH_ORIGINAL_COMMAND'))
    if remote and (args == ['watch'] or
                   (len(args) == 2 and args[0] in ('terminal', 'api', 'image', 'paste', 'speech'))):
        ensure_tmux_session()
    if args == ['ensure-local'] and not os.environ.get('SSH_ORIGINAL_COMMAND'):
        ensure_tmux_session()
        cleanup_legacy_hooks()
        sync_graphical_environment()
        pending_relay = Path.home() / '.local/state/slon/relay-removals.json'
        device_registry = Path.home() / '.local/state/slon/devices.json'
        if pending_relay.is_file() or device_registry.is_file():
            subprocess.Popen([sys.executable, str(Path(__file__).with_name('relay_cleanup.py'))],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    elif args == ['cleanup-hooks'] and not os.environ.get('SSH_ORIGINAL_COMMAND'):
        cleanup_legacy_hooks()
    elif args == ['watch']:
        watch()
    elif len(args) == 1 and args[0] in HISTORY_ACTIONS and not os.environ.get('SSH_ORIGINAL_COMMAND'):
        with control_lock():
            if control_state()['device'] != 'mobile':
                history_move(windows(False), HISTORY_ACTIONS[args[0]], lambda _: None)
    elif len(args) == 2 and args[0] == 'local-terminal' and not os.environ.get('SSH_ORIGINAL_COMMAND'):
        terminal(args[1], device='desktop')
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
