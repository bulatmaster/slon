import shutil
import subprocess
import tempfile
import time
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from codex_tables import convert_copy, plain_tables


class CodexTablesTest(unittest.TestCase):
    def test_price_and_footnote(self):
        table = ('| Код | Количество | Цена за шт. |\n|---|---:|:---:|\n'
                 '| A-1 | 2 | ~$4 000* |\n| Итого | 2 | $8 000 |\n')
        self.assertEqual(plain_tables('До\n\n' + table + '\n* Оценка.'),
                         'До\n\n- Код: A-1\n  Количество: 2\n  Цена за шт.: ~$4 000*\n\n'
                         '- Итого\n  Количество: 2\n  Цена за шт.: $8 000\n\n* Оценка.')

    def test_multiple_and_escaped(self):
        table = 'A | B | C\r\n---|---|---\r\nx\\|y | | 0'
        self.assertEqual(plain_tables(table + '\r\n\r\n' + table),
                         '- A: x|y\r\n  C: 0\r\n\r\n- A: x|y\r\n  C: 0')

    def test_unchanged(self):
        for text in ('ls | grep abc', '|x|y|\n|---|---|\n|1|2|3|',
                     '```md\na|b\n---|---\nx|y\n```', '~~~\na|b\n---|---\nx|y\n~~~'):
            self.assertEqual(plain_tables(text), text)

    @patch('codex_tables.subprocess.run')
    @patch('codex_tables.subprocess.check_output')
    def test_skip_stale_copy(self, read, write):
        read.side_effect = [b'a|b\n---|---\nx|y', b'buffer2\nbuffer1\n']
        convert_copy('test', 'buffer1')
        write.assert_not_called()

    def test_key_value_and_numeric_tables(self):
        tables = ('| Показатель | Оценка |\n|---|---|\n| Страна | 🇮🇳 Индия |\n\n'
                  '| Цена продажи | Разница |\n|---:|---:|\n| $550 | $124 |')
        self.assertEqual(plain_tables(tables),
                         '- Показатель: Страна\n  Оценка: 🇮🇳 Индия\n\n- Цена продажи: $550\n  Разница: $124')

    @unittest.skipUnless(shutil.which('tmux'), 'requires tmux')
    def test_direct_load_buffer_in_codex(self):
        desktop = Path(__file__).resolve().parents[1] / 'desktop'
        hook = next(line for line in (desktop / 'tmux.conf').read_text().splitlines()
                    if line.startswith('set-hook -g after-load-buffer[52]'))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'codex').symlink_to(shutil.which('sleep'))
            tmux = ['tmux', '-S', str(root / 'socket')]
            subprocess.run([*tmux, '-f', '/dev/null', 'new-session', '-d',
                            f'PATH={root}:$PATH exec codex 15'], check=True)
            try:
                subprocess.run([*tmux, 'source-file', '-'],
                               input=hook.replace('@SLON_DESKTOP@', str(desktop)) + '\n',
                               text=True, check=True)
                for _ in range(50):
                    if subprocess.check_output([*tmux, 'display-message', '-p',
                                                '#{pane_current_command}']).strip() == b'codex':
                        break
                    time.sleep(.02)
                subprocess.run([*tmux, 'load-buffer', '-w', '-'],
                               input=b'A|B\n---|---\nx|y', check=True)
                for _ in range(50):
                    result = subprocess.check_output([*tmux, 'save-buffer', '-'])
                    if result == b'- A: x\n  B: y':
                        break
                    time.sleep(.02)
                self.assertEqual(result, b'- A: x\n  B: y')
            finally:
                subprocess.run([*tmux, 'kill-server'], check=True)

    def test_suggestions(self):
        table = ('| Предложение | Моя оценка |\n|---|---|\n'
                 '| Урок → занятие | ✅ Согласен |\n'
                 '| Обучение → практика, репетиция | 🟡 Если соответствует действительности |')
        self.assertEqual(plain_tables(table),
                         '- Предложение: Урок → занятие\n  Моя оценка: ✅ Согласен\n\n'
                         '- Предложение: Обучение → практика, репетиция\n'
                         '  Моя оценка: 🟡 Если соответствует действительности')
