import sys
import sqlite3
import tempfile
import unittest
import time
from unittest.mock import patch
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / 'server'))
from chat_activity import codex_activity
import chat_activity


class ChatActivityTest(unittest.TestCase):
    def test_slow_query_is_interrupted_without_affecting_other_activity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with closing(sqlite3.connect(root / 'state_5.sqlite')) as db:
                db.execute('CREATE TABLE threads (id TEXT, cwd TEXT, title TEXT, name TEXT, archived INTEGER)')
                db.executemany('INSERT INTO threads VALUES (?, ?, ?, ?, ?)',
                               [(str(i), '/p', 'name', None, 0) for i in range(5000)])
                db.commit()
            with closing(sqlite3.connect(root / 'thread_history_1.sqlite')) as db:
                db.execute('CREATE TABLE thread_items (thread_id TEXT, item_type TEXT, created_at_ms INTEGER)')
                db.commit()
            rows = [dict(id='@1', command='codex', cwd='/p', paneTitle='name | p')]
            with patch.object(chat_activity.time, 'monotonic', side_effect=[0] + [1] * 100):
                self.assertEqual(codex_activity(rows, root), {})

    def test_locked_database_does_not_block_listing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with closing(sqlite3.connect(root / 'state_5.sqlite')) as db:
                db.execute('CREATE TABLE threads (id TEXT, cwd TEXT, title TEXT, name TEXT, archived INTEGER)')
                db.commit()
            (root / 'thread_history_1.sqlite').touch()
            rows = [dict(id='@1', command='codex', cwd='/p', paneTitle='name | p')]
            with closing(sqlite3.connect(root / 'state_5.sqlite')) as writer:
                writer.execute('BEGIN EXCLUSIVE')
                start = time.monotonic()
                self.assertEqual(codex_activity(rows, root), {})
                self.assertLess(time.monotonic() - start, .6)
                writer.rollback()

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
            rows[0]['paneTitle'] = '⠧ Chat name | a'
            self.assertEqual(codex_activity(rows, root), {'@1': 120})
            with closing(sqlite3.connect(root / 'thread_history_1.sqlite')) as db:
                db.execute('INSERT INTO thread_items VALUES (?, ?, ?)',
                           ('thread1', 'agentMessage', 999999999999999999))
                db.commit()
            self.assertEqual(codex_activity(rows, root), {})
            rows.append(dict(id='@4', command='codex', cwd='/projects/a', paneTitle='Chat name | a'))
            self.assertEqual(codex_activity(rows, root), {})
