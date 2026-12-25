import unittest
from unittest.mock import patch
from navigation import choose, adjacent_group_number, windows


class NavigationTest(unittest.TestCase):
    rows = [('@8', 'one'), ('@2', 'one'), ('@5', 'two'), ('@9', 'two')]

    def test_unassigned_windows_use_directory_identity_for_shortcuts(self):
        output = '\n'.join('\x1f'.join(row) for row in [
            ('@1', 'Default', '', 'shell', '/a/demo'),
            ('@2', 'Default', '', 'shell', '/b/demo'),
            ('@3', '', '', 'shell', '/a/demo'),
            ('@4', 'project', '', 'shell', '/a/demo/src'),
        ])
        with patch('navigation.tmux', return_value=output):
            rows = windows('projects')
        self.assertEqual(choose(rows, '@1', 'tab', 2), '@3')
        self.assertEqual(choose(rows, '@1', 'group', 2), '@2')
        self.assertEqual(rows[-1], ('@4', 'project'))

    def test_local_number_is_not_global_index(self):
        self.assertEqual(choose(self.rows, '@5', 'tab', 2), '@9')

    def test_group_remembers_stable_id(self):
        self.assertEqual(choose(self.rows, '@8', 'group', 2, '@9'), '@9')

    def test_deleted_or_moved_last_tab_falls_back(self):
        self.assertEqual(choose(self.rows, '@8', 'group', 2, '@2'), '@5')
        self.assertEqual(choose(self.rows, '@8', 'group', 2, '@99'), '@5')

    def test_missing_numbers_do_nothing(self):
        self.assertIsNone(choose(self.rows, '@8', 'group', 3))
        self.assertIsNone(choose(self.rows, '@5', 'tab', 3))

    def test_order_follows_reordered_sidebar(self):
        rows = self.rows[2:] + self.rows[:2]
        self.assertEqual(choose(rows, '@8', 'group', 1, '@9'), '@9')

    def test_group_cycle_wraps_both_directions(self):
        rows = self.rows + [('@12', 'three')]
        self.assertEqual(adjacent_group_number(rows, '@2', 1), 2)
        self.assertEqual(adjacent_group_number(rows, '@9', -1), 1)
        self.assertEqual(adjacent_group_number(rows, '@8', -1), 3)
        self.assertEqual(adjacent_group_number(rows, '@12', 1), 1)
        self.assertIsNone(adjacent_group_number([], '@8', 1))

if __name__ == '__main__':
    unittest.main()
