import unittest
from unittest.mock import patch

from server import notify


class NotificationTest(unittest.TestCase):
    def test_context_retains_empty_final_field(self):
        output = '%1\t@2\tcodex\t/tmp/project\tChat\tDefault\t1\tChat\t\n'
        with patch.object(notify.subprocess, 'check_output', return_value=output):
            row = notify.context('%1')
        self.assertIsNotNone(row)
        self.assertEqual(len(row), 9)
        self.assertEqual(row[-1], '')


if __name__ == '__main__':
    unittest.main()
