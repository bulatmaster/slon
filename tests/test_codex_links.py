import json
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from server.codex_links import resolve_link


class CodexLinksTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / 'state_5.sqlite'
        self.history = self.root / 'thread_history_1.sqlite'
        with closing(sqlite3.connect(self.state)) as db:
            db.execute('create table threads (id text, cwd text, title text, name text, archived integer)')
            db.execute('insert into threads values (?, ?, ?, ?, 0)', ('thread1', '/work/project', 'Chat', None))
            db.commit()
        with closing(sqlite3.connect(self.history)) as db:
            db.execute('create table thread_items (thread_id text, item_type text, rollout_ordinal integer, item_json text)')
            db.commit()
        self.command = 'codex'
        def runner(args, **kwargs):
            return subprocess.CompletedProcess(args, 0, stdout=f'{self.command}\x1f/work/project\x1fChat | project\n')
        self.runner = runner

    def add(self, text, ordinal=1):
        with closing(sqlite3.connect(self.history)) as db:
            db.execute('insert into thread_items values (?, ?, ?, ?)',
                       ('thread1', 'agentMessage', ordinal, json.dumps({'text': text})))
            db.commit()

    def resolve(self, label):
        return resolve_link('%1', label, codex_dir=self.root, socket='isolated', runner=self.runner)

    def test_exact_label_resolves_local_file_without_guessing(self):
        self.add('[Открыть файл](</tmp/report with spaces.pdf>)')
        self.assertEqual(self.resolve('Открыть файл'), 'file:///tmp/report%20with%20spaces.pdf')
        self.assertIsNone(self.resolve('Открыть'))
        self.command = 'bash'
        self.assertIsNone(self.resolve('Открыть файл'))

    def test_parentheses_and_escaping_in_destinations_are_preserved(self):
        self.add(r'[PDF](/tmp/отчёт (итог).pdf) [Сайт](https://example.com/a_(b)) '
                 r'[Экранированный](/tmp/отчёт\(старый\).pdf)')
        self.assertEqual(self.resolve('PDF'), 'file:///tmp/%D0%BE%D1%82%D1%87%D1%91%D1%82%20%28%D0%B8%D1%82%D0%BE%D0%B3%29.pdf')
        self.assertEqual(self.resolve('Сайт'), 'https://example.com/a_(b)')
        self.assertEqual(self.resolve('Экранированный'), 'file:///tmp/%D0%BE%D1%82%D1%87%D1%91%D1%82%28%D1%81%D1%82%D0%B0%D1%80%D1%8B%D0%B9%29.pdf')

    def test_ambiguous_threads_or_targets_and_bad_schemes_are_rejected(self):
        self.add('[Документ](/tmp/one) [Небезопасно](javascript:alert)', 1)
        self.add('[Документ](/tmp/two)', 2)
        self.assertIsNone(self.resolve('Документ'))
        self.assertIsNone(self.resolve('Небезопасно'))
        with closing(sqlite3.connect(self.state)) as db:
            db.execute('insert into threads values (?, ?, ?, ?, 0)', ('thread2', '/work/project', 'Chat', None))
            db.commit()
        self.assertIsNone(self.resolve('Документ'))

    def test_missing_or_changed_schema_is_an_optional_failure(self):
        self.history.unlink()
        self.assertIsNone(self.resolve('Документ'))
        self.assertIsNone(resolve_link('bad', 'Документ', codex_dir=self.root, runner=self.runner))

    def test_incomplete_scan_cannot_claim_a_unique_target(self):
        self.add('[Документ](/tmp/one)')
        with closing(sqlite3.connect(self.history)) as db:
            db.executemany('insert into thread_items values (?, ?, ?, ?)',
                [('thread1', 'agentMessage', i, json.dumps({'text': 'message'})) for i in range(2, 502)])
            db.execute('insert into thread_items values (?, ?, ?, ?)',
                ('thread1', 'agentMessage', 502, json.dumps({'text': '[Документ](/tmp/two)'})))
            db.commit()
        self.assertIsNone(self.resolve('Документ'))


if __name__ == '__main__':
    unittest.main()
