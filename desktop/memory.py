#!/usr/bin/env python3
"""Freeze local agent trees with cgroup v2, page out, thaw without job-control signals."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ICON = Path(__file__).resolve().parent.parent / 'slon/assets/icon.png'
HELPER = '/usr/local/libexec/agent-terminal-pageout'
STATE = Path.home() / '.local/state/agent-terminal/sleep'
CGROOT = Path(f'/sys/fs/cgroup/user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service/app.slice')


def tmux(*args):
    return subprocess.check_output(['tmux', *args], text=True, timeout=5).strip()


def dim_window(window):
    sleeping = tmux('show-option', '-wqv', '-t', window, '@agent_sleeping') == '1'
    for line in tmux('list-panes', '-t', window, '-F', '#{pane_id}|#{pane_start_command}').splitlines():
        pane, command = line.split('|', 1)
        if 'render sidebar' in command or 'render window-header' in command or 'render pane-header' in command:
            continue
        saved = tmux('show-option', '-pqv', '-t', pane, '@agent_original_style')
        if sleeping:
            if not saved:
                original = tmux('show-option', '-pqv', '-t', pane, 'window-style')
                saved = json.dumps(original)
                tmux('set-option', '-p', '-t', pane, '@agent_original_style', saved)
            original = json.loads(saved)
            tmux('select-pane', '-t', pane, '-P', (original + ',dim').lstrip(','))
        elif saved:
            original = json.loads(saved)
            if original:
                tmux('set-option', '-p', '-t', pane, 'window-style', original)
            else:
                tmux('set-option', '-pu', '-t', pane, 'window-style')
            tmux('set-option', '-pu', '-t', pane, '@agent_original_style')


def refresh(window):
    dim_window(window)
    script = Path.home() / '.local/share/agent-terminal/tabby/scripts/signal-daemon.sh'
    if script.exists():
        session = tmux('display-message', '-t', window, '-p', '#{session_id}')
        subprocess.run([str(script), session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)


def info(pid):
    try:
        p = Path('/proc') / str(pid)
        if p.stat().st_uid != os.getuid():
            return None
        fields = (p / 'stat').read_text().rsplit(')', 1)[1].split()
        argv = (p / 'cmdline').read_bytes().split(b'\0')
        return {'pid': pid, 'state': fields[0], 'ppid': int(fields[1]),
                'start': fields[19], 'argv': [s.decode(errors='replace') for s in argv if s]}
    except (OSError, ValueError, IndexError):
        return None


def processes():
    return {int(p.name): v for p in Path('/proc').iterdir()
            if p.name.isdigit() and (v := info(int(p.name)))}


def is_agent(p):
    names = [Path(a).name for a in p['argv'][:2]]
    return any(n in ('codex', 'claude') for n in names) or any(
        '/@anthropic-ai/claude-code/' in a or '/@openai/codex/' in a for a in p['argv'][:2])


def tree(roots, ps):
    result = set(roots)
    while True:
        added = {pid for pid, p in ps.items() if p['ppid'] in result} - result
        if not added:
            return result
        result |= added


def frozen(group):
    return 'frozen 1' in (group / 'cgroup.events').read_text()


def operate(window, wake=False):
    if not re.fullmatch(r'@\d+', window):
        raise ValueError('Invalid window ID')
    socket = tmux('display-message', '-p', '#{socket_path}')
    # Include server PID: a restarted server may reuse @IDs.
    server = tmux('display-message', '-p', '#{pid}')
    key = hashlib.sha256((socket+':'+server).encode()).hexdigest()[:16] + '-' + window[1:]
    group = CGROOT / ('agent-terminal-sleep-' + key)
    statefile = STATE / (key + '.json')
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (STATE / (key + '.lock')).open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if wake:
            if group.exists():
                (group / 'cgroup.freeze').write_text('0')
            statefile.unlink(missing_ok=True)
            tmux('set-option', '-w', '-t', window, '-u', '@agent_sleeping')
            refresh(window)
            return
        if group.exists() and frozen(group):
            tmux('set-option', '-w', '-t', window, '@agent_sleeping', '1')
            refresh(window)
            return
        if not Path(HELPER).exists():
            raise RuntimeError('Не установлен помощник выгрузки памяти')
        swap = dict(line.split(':', 1) for line in Path('/proc/meminfo').read_text().splitlines())
        if int(swap['SwapFree'].split()[0]) < 65536:
            raise RuntimeError('Недостаточно свободного swap')
        panes = {int(pid) for pid in tmux('list-panes', '-t', window, '-F', '#{pane_pid}').splitlines()}
        ps = processes()
        descendants = tree(panes, ps)
        roots = {pid for pid in descendants if pid in ps and is_agent(ps[pid])}
        if not roots:
            raise RuntimeError('В этой вкладке нет локального Codex или Claude')
        # Shell ancestors must freeze too, so their foreground-job state stays intact.
        ancestors = set()
        for root in roots:
            parent = ps[root]['ppid']
            while parent in descendants and parent in ps:
                ancestors.add(parent)
                if parent in panes:
                    break
                parent = ps[parent]['ppid']
        group.mkdir(exist_ok=True)
        server_info = info(int(server))
        identity = {k: server_info[k] for k in ('pid', 'start')} if server_info else None
        statefile.write_text(json.dumps({'socket': socket, 'server': identity,
                                        'window': window, 'group': group.name}))
        try:
            (group / 'cgroup.freeze').write_text('1')
            for _ in range(40):
                ps = processes()
                targets = tree(roots, ps) | ancestors
                members = {int(pid) for pid in (group / 'cgroup.procs').read_text().split()}
                # Zombies have already exited and cannot join a cgroup. They may
                # remain in /proc until their parent reaps them.
                pending = {pid for pid in targets if pid in ps and ps[pid]['state'] != 'Z'} - members
                for pid in sorted(pending):
                    p = ps.get(pid)
                    if not p or p['state'] == 'Z':
                        continue
                    current = info(pid)
                    if current and current['start'] == p['start']:
                        try:
                            (group / 'cgroup.procs').write_text(str(pid))
                        except ProcessLookupError:
                            pass
                time.sleep(.05)
                if not pending and frozen(group):
                    break
            else:
                raise RuntimeError('Не удалось заморозить дерево процессов')
            tmux('set-option', '-w', '-t', window, '@agent_sleeping', '1')
            refresh(window)
            for pid in (group / 'cgroup.procs').read_text().split():
                subprocess.run([HELPER, pid], check=True, capture_output=True, timeout=60)
        except BaseException:
            (group / 'cgroup.freeze').write_text('0')
            statefile.unlink(missing_ok=True)
            tmux('set-option', '-w', '-t', window, '-u', '@agent_sleeping')
            refresh(window)
            raise
        # Empty groups from closed windows have no processes and are safe to remove.
        for old in CGROOT.glob('agent-terminal-sleep-*'):
            try:
                old.rmdir()
            except OSError:
                pass


def cleanup():
    """Thaw orphaned groups after a window/server closes, including external tmux commands."""
    for path in STATE.glob('*.json'):
        try:
            with path.with_suffix('.lock').open('w') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                data = json.loads(path.read_text())
                if not re.fullmatch(r'agent-terminal-sleep-[0-9a-f]{16}-[0-9]+', data['group']):
                    continue
                group = CGROOT / data['group']
                original = data['server']
                current = info(original['pid']) if original else None
                if current and current['start'] == original['start']:
                    result = subprocess.run(['tmux', '-S', data['socket'], 'list-windows', '-a',
                                             '-F', '#{window_id}'], capture_output=True, text=True, timeout=5)
                    if result.returncode != 0 or data['window'] in result.stdout.splitlines():
                        continue  # transient tmux error is not authorization to thaw
                if group.exists():
                    (group / 'cgroup.freeze').write_text('0')
                    try:
                        group.rmdir()
                    except OSError:
                        pass
                path.unlink(missing_ok=True)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            continue


def main():
    if sys.argv[1:] == ['cleanup']:
        cleanup()
        return 0
    if len(sys.argv) < 3 or sys.argv[1] not in ('sleep', 'wake'):
        return 2
    errors = []
    for window in sys.argv[2:]:
        try:
            operate(window, sys.argv[1] == 'wake')
        except Exception as e:
            errors.append(f'{window}: {e}')
    if errors:
        subprocess.run(['notify-send', '-a', 'Агенты', '--icon', str(ICON), 'Выгрузка памяти', '\n'.join(errors)])
        print('\n'.join(errors), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
