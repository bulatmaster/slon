"""Handle tmux detach hooks that no longer include a client tty."""
import unittest
from unittest import mock

import sidebar_mode


class DetachedClientTest(unittest.TestCase):
    def run_detach(self, tty, clients, device='desktop'):
        values = {'@slon_native_tty': '/dev/pts/1', '@slon_device': device}
        with mock.patch.object(sidebar_mode, 'option', side_effect=lambda key, value=None: values.get(key) if value is None else values.update({key: value})), \
             mock.patch.object(sidebar_mode, 'tmux', return_value=clients), \
             mock.patch.object(sidebar_mode, 'request') as request:
            sidebar_mode.detached(tty)
        return values, request

    def test_missing_tty_restores_tui_only_after_native_client_leaves(self):
        values, request = self.run_detach('', '/dev/pts/2')
        request.assert_called_once_with(False)
        self.assertEqual(values['@slon_native_tty'], '')

    def test_missing_tty_does_not_disturb_attached_native_client(self):
        values, request = self.run_detach('', '/dev/pts/1\n/dev/pts/2')
        request.assert_not_called()
        self.assertEqual(values['@slon_native_tty'], '/dev/pts/1')

    def test_unrelated_or_mobile_detach_does_not_change_mode(self):
        for tty, device in [('/dev/pts/2', 'desktop'), ('', 'mobile')]:
            with self.subTest(tty=tty, device=device):
                _, request = self.run_detach(tty, '', device)
                request.assert_not_called()

    def test_hook_without_tty_argument_is_accepted(self):
        for action in ('attached', 'detached'):
            with self.subTest(action=action), \
                 mock.patch.object(sidebar_mode.sys, 'argv', ['sidebar_mode.py', action]), \
                 mock.patch.object(sidebar_mode, 'attach') as attach, \
                 mock.patch.object(sidebar_mode, 'detached') as detached:
                sidebar_mode.main()
                (attach if action == 'attached' else detached).assert_called_once_with('')


if __name__ == '__main__':
    unittest.main()
