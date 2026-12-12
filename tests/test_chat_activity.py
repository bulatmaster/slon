import sys
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / 'server'))
from chat_activity import codex_activity


class ChatActivityTest(unittest.TestCase):
    def test_only_messages_and_unambiguous_codex_panes_count(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with closing(sqlite3.connect(root / 'state_5.sqlite')) as db:
                db.execute('CREATE TABLE threads (id TEXT, cwd TEXT, title TEXT, name TEXT, archived INTEGER)')
                db.executemany('INSERT INTO threads VALUES (?, ?, ?, ?, ?)', [
                    ('thread1', '/projects/a', 'Original title', 'Chat name', 0),
                    ('thread2', '/projects/a', 'Same', None, 0),
                    ('thread3', '/projects/a', 'Same', None, 0),
                ])
                db.commit()
            with closing(sqlite3.connect(root / 'thread_history_1.sqlite')) as db:
                db.execute('CREATE TABLE thread_items (thread_id TEXT, item_type TEXT, created_at_ms INTEGER)')
                db.executemany('INSERT INTO thread_items VALUES (?, ?, ?)', [
                    ('thread1', 'userMessage', 100000), ('thread1', 'agentMessage', 120000),
                    ('thread1', 'commandExecution', 190000), ('thread1', 'reasoning', 200000),
                ])
                db.commit()
            rows = [
                dict(id='@1', command='codex', cwd='/projects/a', paneTitle='Chat name | a'),
                dict(id='@2', command='codex', cwd='/projects/a', paneTitle='Same | a'),
                dict(id='@3', command='bash', cwd='/projects/a', paneTitle='Chat name | a'),
            ]
            self.assertEqual(codex_activity(rows, root), {'@1': 120})
            rows.append(dict(id='@4', command='codex', cwd='/projects/a', paneTitle='Chat name | a'))
            self.assertEqual(codex_activity(rows, root), {})
