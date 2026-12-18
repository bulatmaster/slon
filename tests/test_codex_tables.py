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
                         'До\n\n- Код: A-1, Количество: 2, Цена за шт.: ~$4 000*\n'
                         '- Итого, Количество: 2, Цена за шт.: $8 000\n\n* Оценка.')

    def test_multiple_and_escaped(self):
        table = 'A | B | C\r\n---|---|---\r\nx\\|y | | 0'
        self.assertEqual(plain_tables(table + '\r\n\r\n' + table),
                         '- A: x|y, C: 0\r\n\r\n- A: x|y, C: 0')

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
