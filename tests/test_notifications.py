import json
import os
from pathlib import Path
import shlex
import tempfile
import unittest
from unittest.mock import patch

from server import install_claude_hooks, notify


class NotificationTest(unittest.TestCase):
    def test_context_retains_empty_final_field(self):
        output = '%1\t@2\tcodex\t/tmp/project\tChat\tDefault\t1\tChat\t\n'
        with patch.object(notify.subprocess, 'check_output', return_value=output):
            row = notify.context('%1')
        self.assertIsNotNone(row)
        self.assertEqual(len(row), 9)
        self.assertEqual(row[-1], '')

    def test_separate_only_claude_automatic_title_marker(self):
        for marker in ('✳', '✳️', '✳︎'):
            self.assertEqual(notify.session_title('claude', marker + ' Чат ✳', 'Shell', ''), ('✳', 'Чат ✳'))
        self.assertEqual(notify.session_title('claude', '✳ Чат', '✳ Моё имя', '1'), ('', '✳ Моё имя'))
        self.assertEqual(notify.session_title('codex', '✳ Чат', 'Shell', ''), ('', '✳ Чат'))
        self.assertEqual(notify.session_title('claude', '✳ ', 'Shell', ''), ('✳', 'Shell'))

    def test_install_claude_hooks_once_without_codex(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ, HOME=directory, CLAUDE_CONFIG_DIR=''):
            home = Path(directory)
            settings = home / '.claude/settings.json'
            settings.parent.mkdir()
            existing = {'hooks': [{'type': 'command', 'command': 'existing'}]}
            original = json.dumps({'theme': 'dark', 'hooks': {'Stop': [existing]}})
            settings.write_text(original)
            install_claude_hooks.install()
            install_claude_hooks.install()
            config = json.loads(settings.read_text())
            self.assertEqual(config['theme'], 'dark')
            self.assertEqual(config['hooks']['Stop'][0], existing)
            self.assertEqual(len(config['hooks']['Stop']), 2)
            self.assertEqual(len(config['hooks']['Notification']), 1)
            for event in ('Stop', 'Notification'):
                hook, = config['hooks'][event][-1]['hooks']
                self.assertEqual(shlex.split(hook['command']), ['python3', notify.__file__, 'claude'])
            matcher = config['hooks']['Notification'][0]['matcher']
            self.assertIn('permission_prompt', matcher.split('|'))
            self.assertNotIn('idle_prompt', matcher.split('|'))
            backup, = home.glob('.cache/agent-terminal/config-backups/*/claude-settings.json')
            self.assertEqual(backup.read_text(), original)
            self.assertFalse((home / '.codex').exists())


if __name__ == '__main__':
    unittest.main()
