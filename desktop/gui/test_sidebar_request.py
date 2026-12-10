"""A mode flag is not an acknowledgement that asynchronous cleanup finished."""
import unittest
from unittest.mock import patch

import sidebar_mode


class SidebarRequestTest(unittest.TestCase):
    def test_retries_cleanup_when_startup_creates_a_late_renderer(self):
        now = [0.0]
        reads = [0]

        def tmux(*args):
            if args[0] == 'display-message':
                return '$0'
            if args[0] == 'show-options':
                return '1'
            reads[0] += 1
            # First cleanup sees no pane, then the daemon's startup finishes.
            return 'render sidebar' if 2 <= reads[0] <= 7 else 'bash'

        with patch.object(sidebar_mode, 'tmux', side_effect=tmux), \
             patch.object(sidebar_mode.socket, 'socket') as connection, \
             patch.object(sidebar_mode.time, 'monotonic', side_effect=lambda: now[0]), \
             patch.object(sidebar_mode.time, 'sleep', side_effect=lambda delay: now.__setitem__(0, now[0] + delay)):
            sidebar_mode.request(True)
        self.assertGreaterEqual(connection.return_value.__enter__.return_value.sendall.call_count, 2)
        self.assertGreaterEqual(now[0], 1.2)


if __name__ == '__main__':
    unittest.main()
