import importlib.util
from pathlib import Path
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location('find_tab', Path(__file__).with_name('find-tab.py'))
find_tab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(find_tab)


class PickerViewportTests(unittest.TestCase):
    def test_twelve_results_and_counts_follow_selection_and_filter(self):
        class Screen:
            def __init__(self, height=21, keys=None):
                self.height = height
                self.keys = iter(keys if keys is not None else
                                 [find_tab.curses.KEY_DOWN] * 43 +
                                 [find_tab.curses.KEY_UP] * 13 + ['\x15', 'Z', '\x1b'])
                self.frames = []
                self.cells = {}
                self.x = 0
            def keypad(self, _enabled): pass
            def getmaxyx(self): return self.height, 90
            def erase(self): self.cells = {}
            def addnstr(self, y, x, text, limit, _attr):
                self.cells.setdefault(y, []).append((x, text[:limit]))
                self.x = x + len(text[:limit])
            def getyx(self): return 0, self.x
            def move(self, *_args): pass
            def refresh(self):
                self.frames.append({y: ''.join(text for _, text in sorted(parts))
                                    for y, parts in self.cells.items()})
            def get_wch(self): return next(self.keys)

        rows = [dict(window=f'@{i}', title=f'Вкладка {i:02}', group='Проект') for i in range(30)]
        rows[-1]['title'] = 'Z единственная'
        screen = Screen()
        previews = []
        with mock.patch.object(find_tab.curses, 'curs_set'), \
             mock.patch.object(find_tab.curses, 'set_escdelay'), \
             mock.patch.object(find_tab.curses, 'has_colors', return_value=False):
            self.assertIsNone(find_tab.pick(screen, rows, previews.append))
        first = screen.frames[0]
        self.assertEqual(sum('Вкладка' in first.get(y, '') for y in range(7, 19)), 12)
        self.assertNotIn('выше', first.get(6, ''))
        self.assertIn('ниже: 18', first[19])
        scrolled = screen.frames[13]
        self.assertIn('выше: 2', scrolled[6])
        self.assertIn('ниже: 16', scrolled[19])
        last = screen.frames[43]
        self.assertIn('выше: 18', last[6])
        self.assertNotIn('ниже', last.get(19, ''))
        upwards = screen.frames[56]
        self.assertIn('выше: 16', upwards[6])
        self.assertIn('ниже: 2', upwards[19])
        filtered = screen.frames[-1]
        self.assertIn('Z единственная', filtered[7])
        self.assertNotIn('выше', filtered.get(6, ''))
        self.assertNotIn('ниже', filtered.get(19, ''))
        self.assertEqual(previews[-1]['window'], '@29')
        small = Screen(14, [find_tab.curses.KEY_DOWN] * 6 + ['\x1b'])
        with mock.patch.object(find_tab.curses, 'curs_set'), \
             mock.patch.object(find_tab.curses, 'set_escdelay'), \
             mock.patch.object(find_tab.curses, 'has_colors', return_value=False):
            self.assertIsNone(find_tab.pick(small, rows, lambda _row: None))
        self.assertEqual(sum('Вкладка' in small.frames[0].get(y, '') for y in range(7, 12)), 5)
        self.assertIn('ниже: 25', small.frames[0][12])
        self.assertIn('выше: 2', small.frames[-1][6])
        self.assertIn('ниже: 23', small.frames[-1][12])


if __name__ == '__main__':
    unittest.main()
