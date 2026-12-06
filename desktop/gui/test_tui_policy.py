import unittest
from unittest.mock import patch

import tui_policy as policy


class TuiPolicyTest(unittest.TestCase):
    def run_action(self, action, values=None, clients=''):
        values = dict(values or {})
        def option(key, value=None):
            if value is not None:
                values[key] = value
            return values.get(key, '')
        def legacy():
            if action != 'attached':
                policy.backend.request(action == 'on')
        with patch.object(policy.sys, 'argv', ['policy', action, '/dev/pts/7']), \
             patch.object(policy.backend, 'option', side_effect=option), \
             patch.object(policy.backend, 'tmux', return_value=clients), \
             patch.object(policy.backend, 'main', side_effect=legacy), \
             patch.object(policy.backend, 'request') as request:
            policy.main()
        return values, request

    def test_explicit_terminal_enables_tui(self):
        values, request = self.run_action('terminal')
        request.assert_called_once_with(False)
        self.assertEqual(values['@slon_tui_tty'], '/dev/pts/7')

    def test_gui_close_and_detach_keep_tui_disabled(self):
        for action in ('off', 'detached', 'on'):
            with self.subTest(action=action):
                _, request = self.run_action(action)
                request.assert_called_once_with(True)

    def test_terminal_detach_disables_tui(self):
        values, request = self.run_action('detached', {'@slon_tui_tty': '/dev/pts/7'})
        self.assertEqual(values['@slon_tui_tty'], '')
        self.assertTrue(all(call.args == (True,) for call in request.call_args_list))

    def test_other_detach_preserves_explicit_terminal(self):
        _, request = self.run_action('detached', {'@slon_tui_tty': '/dev/pts/8'}, '/dev/pts/8')
        request.assert_called_once_with(False)

    def test_wrapper_exit_clears_explicit_mode(self):
        values, request = self.run_action('off', {'@slon_tui_tty': '/dev/pts/7'})
        self.assertEqual(values['@slon_tui_tty'], '')
        request.assert_called_once_with(True)
