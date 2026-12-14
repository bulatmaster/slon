#!/usr/bin/env python3
"""Optional, bounded resolution of Codex markdown links lacking terminal OSC 8.

Only an unambiguous Codex pane/thread and a unique exact visible label are
accepted. An absent, changed or busy Codex database simply yields no result.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
from urllib.parse import unquote, urlsplit

def markdown_targets(text, label):
    """Find exact-label destinations, including balanced or escaped parentheses."""
    pattern = re.compile(r'\[' + re.escape(label) + r'\]\(')
    results = []
    for index, match in enumerate(pattern.finditer(text)):
        if index >= 128:
            return None  # An incomplete scan cannot establish uniqueness.
        start = match.end()
        if start < len(text) and text[start] == '<':
            end = text.find('>', start + 1, start + 8194)
            if end >= 0 and end + 1 < len(text) and text[end + 1] == ')':
                results.append(text[start + 1:end])
            continue
        depth, chars, cursor = 0, [], start
        while cursor < len(text) and cursor - start <= 8192:
            char = text[cursor]
            if char in '\r\n':
                break
            if char == '\\' and cursor + 1 < len(text) and text[cursor + 1] in r'\\()':
                chars.append(text[cursor + 1])
                cursor += 2
                continue
            if char == '(':
                depth += 1
            elif char == ')':
                if depth == 0:
                    if chars:
                        results.append(''.join(chars))
                    break
                depth -= 1
            chars.append(char)
            cursor += 1
    return results


def resolve_link(pane, label, *, codex_dir=None, socket=None, runner=subprocess.run):
    if not isinstance(pane, str) or not re.fullmatch(r'%[0-9]+', pane):
        return None
    if not isinstance(label, str) or not 1 <= len(label) <= 512 or any(ord(c) < 32 for c in label):
        return None
    root = Path(codex_dir or Path.home() / '.codex')
    socket = socket or os.environ.get('SLON_SOCKET', 'agent-terminal')
    deadline = time.monotonic() + .5
    try:
        result = runner(['tmux', '-L', socket, 'display-message', '-p', '-t', pane,
                         '#{pane_current_command}\x1f#{pane_current_path}\x1f#{pane_title}'],
                        capture_output=True, text=True, timeout=.5, check=True)
        command, cwd, title = result.stdout.rstrip('\n').split('\x1f')
        if command != 'codex' or not cwd.startswith('/'):
            return None
        title = title.removesuffix(' | ' + Path(cwd).name)
        def database(name):
            db = sqlite3.connect(f'{(root / name).as_uri()}?mode=ro', uri=True, timeout=.05)
            db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 500)
            return db
        with closing(database('state_5.sqlite')) as db:
            threads = db.execute('SELECT id FROM threads WHERE archived = 0 AND cwd = ? '
                                 'AND (title = ? OR name = ?) LIMIT 2', (cwd, title, title)).fetchall()
        if len(threads) != 1:
            return None
        targets = set()
        total = 0
        with closing(database('thread_history_1.sqlite')) as db:
            rows = db.execute("SELECT item_json FROM thread_items WHERE thread_id = ? AND item_type = 'agentMessage' "
                              'ORDER BY rollout_ordinal DESC LIMIT 501', (threads[0][0],))
            for index, (raw,) in enumerate(rows):
                # Never claim uniqueness if the scan had to stop early.
                if index == 500:
                    return None
                if not isinstance(raw, str) or len(raw) > 524288:
                    return None
                total += len(raw)
                if total > 2 * 1024 * 1024 or time.monotonic() >= deadline:
                    return None
                item = json.loads(raw)
                text = item.get('text') if isinstance(item, dict) else None
                if not isinstance(text, str) or label not in text:
                    continue
                matches = markdown_targets(text, label)
                if matches is None:
                    return None
                for target in matches:
                    if any(ord(char) < 32 or ord(char) == 127 for char in unquote(target)):
                        continue
                    if target.startswith('/'):
                        uri = Path(target).as_uri()
                    else:
                        uri = target
                    parsed = urlsplit(uri)
                    if (parsed.scheme in ('http', 'https') and parsed.hostname) or (
                        parsed.scheme == 'file' and parsed.hostname in (None, '', 'localhost')
                        and parsed.path.startswith('/') and not parsed.query and not parsed.fragment):
                        targets.add(uri)
                    if len(targets) > 1:
                        return None
        return next(iter(targets)) if len(targets) == 1 else None
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, subprocess.SubprocessError):
        return None


def main():
    try:
        request = json.loads(sys.stdin.readline(4097))
        result = resolve_link(request.get('pane'), request.get('label'))
    except (ValueError, AttributeError, TypeError):
        result = None
    print(json.dumps({'uri': result}, ensure_ascii=False))


if __name__ == '__main__':
    main()
