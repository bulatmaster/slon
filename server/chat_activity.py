"""Message timestamps for identifiable Codex conversations, independent of terminal redraws."""
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
import sqlite3
import time

QUERY_BUDGET = .15
LOCK_TIMEOUT = .05


def codex_activity(rows, codex_dir=None):
    """Return timestamps only when a pane unambiguously matches a Codex thread.

    Thread names and working directories are used for matching; no message text is read.
    Other agents and ambiguous or unavailable histories are left unknown.
    """
    codex_dir = Path(codex_dir or Path.home() / '.codex')
    state = codex_dir / 'state_5.sqlite'
    history = codex_dir / 'thread_history_1.sqlite'
    candidates = [row for row in rows if row.get('command') == 'codex']
    if not candidates or not state.is_file() or not history.is_file():
        return {}
    deadline = time.monotonic() + QUERY_BUDGET
    def limit(db):
        # SQLite's timeout covers locks only; cap expensive queries as well.
        db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        return db
    try:
        with closing(limit(sqlite3.connect(f'{state.as_uri()}?mode=ro', uri=True, timeout=LOCK_TIMEOUT))) as db:
            threads = db.execute('SELECT id, cwd, title, name FROM threads WHERE archived = 0').fetchall()
        by_key = defaultdict(set)
        for thread_id, cwd, title, name in threads:
            for label in {title, name} - {None, ''}:
                by_key[(cwd, label)].add(thread_id)
        matched = {}
        for row in candidates:
            cwd = row['cwd']
            title = row['paneTitle'].removesuffix(' | ' + Path(cwd).name)
            ids = by_key.get((cwd, title), set())
            # A running turn adds a rotating braille glyph to the pane title.
            if not ids and len(title) > 2 and 0x2800 <= ord(title[0]) <= 0x28ff and title[1] == ' ':
                ids = by_key.get((cwd, title[2:]), set())
            if len(ids) == 1:
                matched[row['id']] = next(iter(ids))
        counts = Counter(matched.values())
        matched = {window: thread for window, thread in matched.items() if counts[thread] == 1}
        if not matched:
            return {}
        with closing(limit(sqlite3.connect(f'{history.as_uri()}?mode=ro', uri=True, timeout=LOCK_TIMEOUT))) as db:
            result = {}
            for window, thread in matched.items():
                value = db.execute("SELECT MAX(created_at_ms) FROM thread_items WHERE thread_id = ? AND item_type IN ('userMessage', 'agentMessage')", (thread,)).fetchone()[0]
                # Reject values outside the supported calendar range rather
                # than letting an unexpected schema poison the whole sidebar.
                if isinstance(value, (int, float)) and 0 < value <= 253402300799000:
                    result[window] = int(value // 1000)
            return result
    except (OSError, sqlite3.Error, ValueError):
        return {}
