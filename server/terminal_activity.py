"""Track newly added terminal lines without persisting terminal contents."""
from difflib import SequenceMatcher
from collections import Counter
import fcntl
import hashlib
import json
from pathlib import Path
import time


def terminal_activity(rows, tmux, socket, session, state_dir=None, now=None, instance=None):
    root = Path(state_dir or Path.home() / '.cache/slon/activity')
    try:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        key = hashlib.sha256((socket + '\0' + session).encode()).hexdigest()
        with (root / (key + '.lock')).open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            path = root / (key + '.json')
            try:
                state = json.loads(path.read_text())
                if not isinstance(state, dict):
                    state = {}
            except (OSError, ValueError):
                state = {}
            if instance is not None and state.get('instance') != instance:
                state = {}
            current_time = int(now if now is not None else time.time())
            if current_time - state.get('checked', 0) < 1:
                return state.get('times', {})
            previous = state.get('panes', {})
            times = state.get('times', {})
            if not isinstance(previous, dict) or not isinstance(times, dict):
                previous, times = {}, {}
            old_sizes = state.get('sizes', {})
            if not isinstance(old_sizes, dict):
                old_sizes = {}
            snapshots, sizes = {}, {}
            for row in rows:
                pane, window = row['pane'], row['id']
                try:
                    output = tmux('capture-pane', '-p', '-J', '-S', '-500', '-t', pane)
                except (OSError, RuntimeError):
                    # Preserve the last successful snapshot so output produced
                    # during a temporary capture failure is seen on retry.
                    if isinstance(previous.get(pane), list):
                        snapshots[pane] = previous[pane]
                        sizes[pane] = old_sizes.get(pane)
                    continue
                lines = [hashlib.blake2s(line.rstrip().encode(), digest_size=12).hexdigest()
                         for line in output.splitlines() if line.strip()]
                snapshots[pane] = lines
                size = sizes[pane] = row.get('size')
                old = previous.get(pane)
                # Width and height changes can reflow history and add rows to
                # full-screen apps even though nobody used the terminal.
                if old_sizes.get(pane) == size and isinstance(old, list) and old != lines:
                    changes = SequenceMatcher(a=old, b=lines, autojunk=False).get_opcodes()
                    # A redraw can reorder existing rows; that produces an
                    # insertion and a deletion in the diff without new text.
                    added = Counter(lines) - Counter(old)
                    # A program can replace a status line and append output
                    # between snapshots. SequenceMatcher groups both into a
                    # single growing replacement rather than an insertion.
                    if added and any((kind == 'insert' or
                                      (kind == 'replace' and j2 - j1 > i2 - i1))
                                     and any(added[line] for line in lines[j1:j2])
                                     for kind, i1, i2, j1, j2 in changes):
                        times[window] = current_time
            valid = {row['id'] for row in rows}
            times = {key: value for key, value in times.items() if key in valid and isinstance(value, int)}
            data = json.dumps({'checked': current_time, 'panes': snapshots, 'times': times, 'sizes': sizes, 'instance': instance})
            temp = path.with_suffix('.tmp')
            temp.write_text(data)
            temp.chmod(0o600)
            temp.replace(path)
            return times
    except (OSError, ValueError, TypeError):
        return {}
