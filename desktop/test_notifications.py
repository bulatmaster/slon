import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('agent_notify', Path(__file__).with_name('notify.py'))
n = importlib.util.module_from_spec(spec)
spec.loader.exec_module(n)

class NotificationsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.patches = [patch.object(n, 'STATE', Path(self.temp.name)), patch.dict(os.environ, {'TMUX': '/tmp/tmux-1000/agent-terminal,1,0', 'TMUX_PANE': '%6'}), patch.object(n, 'context', return_value=['%6','@3','codex','/home/bulat/Projects/_environment','Настроить <терминал> | _environment','_environment','1','Original window','0']), patch.object(n.subprocess, 'check_output', return_value='42\n'), patch.object(n.time, 'sleep'), patch.object(n, 'tmux', return_value='')]
        self.mocks = [p.start() for p in self.patches]
        for p in self.patches: self.addCleanup(p.stop)
    def test_codex_completion_and_duplicate_bell(self):
        n.main(['codex',json.dumps({'type':'agent-turn-complete','turn-id':'turn-1'})])
        n.main(['bell','@3'])
        self.assertEqual(self.mocks[3].call_count,1)
        self.mocks[5].assert_called_once_with('set-option', '-w', '-t', '@3', '@agent_attention', '1')
        cmd=self.mocks[3].call_args.args[0]
        self.assertEqual(cmd[-1], '🔔 Настроить <терминал> | _environment')
        self.assertIn('--app-name=SLON', cmd)
        self.assertIn('--hint=string:desktop-entry:slon', cmd)
        self.assertIn(f'--icon={n.ICON}', cmd)
        self.assertTrue(n.ICON.is_file())
    def test_claude_stop_and_permission(self):
        self.mocks[2].return_value[-2:] = ['Переименованная вкладка', '1']
        for event in [{'hook_event_name':'Stop'},{'hook_event_name':'Notification','notification_type':'permission_prompt'}]:
            with patch('sys.stdin',io.StringIO(json.dumps(event))): n.main(['claude'])
        self.assertEqual(self.mocks[3].call_count,2)
        self.assertEqual(self.mocks[3].call_args.args[0][-1], '🔔 Переименованная вкладка')
    def test_outside_our_terminal_is_ignored(self):
        with patch.dict(os.environ,{'TMUX':'/tmp/tmux-1000/other,1,0'}):
            n.main(['codex',json.dumps({'type':'agent-turn-complete'})])
        self.mocks[3].assert_not_called()
    def test_unrelated_event_and_shell_bell_are_ignored(self):
        n.main(['codex',json.dumps({'type':'other'})])
        self.mocks[2].return_value[2]='bash'
        n.main(['bell','@3'])
        self.mocks[3].assert_not_called()
    def test_context_prefers_agent_and_excludes_sidebar(self):
        self.patches[2].stop()
        with patch.object(n,'tmux',return_value='%7\t@3\tsidebar-renderer\t/tmp\tSidebar\tproject\t1\tWindow\t0\n%6\t@3\tcodex\t/projects/project\tTitle\tproject\t0\tWindow\t0'):
            self.assertEqual(n.context('@3')[0],'%6')
            self.assertIsNone(n.context('; malicious'))

if __name__=='__main__':unittest.main()
