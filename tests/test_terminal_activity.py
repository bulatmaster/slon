import sys
import json
import os
import tempfile
import subprocess
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / 'server'))
from terminal_activity import terminal_activity
import activity_observer


class TerminalActivityTest(unittest.TestCase):
    def test_observer_retries_after_transient_tmux_errors(self):
        fd = os.open(os.devnull, os.O_RDONLY)
        rows = [dict(id='@1', pane='%1')]
        with patch.object(sys, 'argv', ['activity_observer.py', str(fd)]), \
             patch.object(activity_observer.slon, 'windows', side_effect=[
                 RuntimeError('transient failure'), subprocess.TimeoutExpired('tmux', 5), rows]), \
             patch.object(activity_observer.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)), \
             patch.object(activity_observer.slon, 'activity_instance', return_value='test-instance'), \
             patch.object(activity_observer.slon, 'terminal_activity') as record, \
             patch.object(activity_observer.time, 'sleep', side_effect=[None, None, StopIteration]):
            with self.assertRaises(StopIteration):
                activity_observer.main()
        record.assert_called_once()
        self.assertEqual(record.call_args.args[0], rows)

    def test_observer_checks_all_panes_of_each_window(self):
        fd = os.open(os.devnull, os.O_RDONLY)
        rows = [dict(id='@1', pane='%1', activityPanes=['%1', '%2'])]
        with patch.object(sys, 'argv', ['activity_observer.py', str(fd)]), \
             patch.object(activity_observer, 'CleanupScheduler'), \
             patch.object(activity_observer.slon, 'windows', return_value=rows), \
             patch.object(activity_observer.slon, 'activity_instance', return_value='test-instance'), \
             patch.object(activity_observer.slon, 'terminal_activity') as record, \
             patch.object(activity_observer.time, 'sleep', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                activity_observer.main()
        self.assertEqual(record.call_args.args[0], [dict(id='@1', pane='%1'), dict(id='@1', pane='%2')])

    def test_new_server_instance_discards_old_window_activity(self):
        rows = [dict(id='@0', pane='%0')]
        current = ['old']
        with tempfile.TemporaryDirectory() as root:
            def check(now, instance):
                return terminal_activity(rows, lambda *args: '\n'.join(current), 's', 's', root, now, instance)
            self.assertEqual(check(100, 'old'), {})
            current.append('output')
            self.assertEqual(check(101, 'old'), {'@0': 101})
            current[:] = ['new shell']
            self.assertEqual(check(102, 'new'), {})

    def test_new_lines_count_but_redraws_and_replacements_do_not(self):
        rows = [dict(id='@1', pane='%1')]
        current = ['prompt']
        def capture(*args):
            return '\n'.join(current)
        with tempfile.TemporaryDirectory() as root:
            def check(now):
                return terminal_activity(rows, capture, 'socket', 'session', root, now)
            self.assertEqual(check(100), {})
            self.assertEqual(check(101), {})
            current[:] = ['progress 10%']
            self.assertEqual(check(102), {})
            current[:] = ['progress 20%']
            self.assertEqual(check(103), {})
            current.append('new output')
            self.assertEqual(check(104), {'@1': 104})
            self.assertEqual(check(105), {'@1': 104})
            self.assertNotIn('new output', next(Path(root).glob('*.json')).read_text())

    def test_bad_cache_or_capture_failure_does_not_break_listing(self):
        with tempfile.TemporaryDirectory() as root:
            def broken(*args):
                raise RuntimeError('pane disappeared')
            self.assertEqual(terminal_activity([dict(id='@1', pane='%1')], broken, 's', 's', root, 1), {})

    def test_capture_failure_keeps_snapshot_and_detects_output_on_retry(self):
        rows = [dict(id='@1', pane='%1')]
        current = ['existing line']
        failed = False
        def capture(*args):
            if failed:
                raise RuntimeError('temporary tmux error')
            return '\n'.join(current)
        with tempfile.TemporaryDirectory() as root:
            check = lambda now: terminal_activity(rows, capture, 's', 's', root, now)
            self.assertEqual(check(100), {})
            failed = True
            current.append('new output during failure')
            self.assertEqual(check(101), {})
            failed = False
            self.assertEqual(check(102), {'@1': 102})
            self.assertEqual(check(103), {'@1': 102})

    def test_redraw_reordering_rows_is_not_activity(self):
        rows = [dict(id='@1', pane='%1')]
        current = ['header', 'one', 'two', 'footer']
        with tempfile.TemporaryDirectory() as root:
            check = lambda now: terminal_activity(rows, lambda *args: '\n'.join(current), 's', 's', root, now)
            self.assertEqual(check(100), {})
            current[:] = ['header', 'two', 'one', 'footer']
            self.assertEqual(check(101), {})

    def test_resize_redraw_does_not_move_inactive_tab_above_new_tab(self):
        older = dict(id='@1', pane='%1', size='80x24')
        new = dict(id='@2', pane='%2', size='80x24')
        output = {'%1': 'existing conversation', '%2': 'new shell'}
        with tempfile.TemporaryDirectory() as root:
            def check(rows, now):
                return terminal_activity(rows, lambda *args: output[args[-1]],
                                         's', 's', root, now)
            self.assertEqual(check([older], 100), {})
            older['size'] = '40x24'
            output['%1'] = 'existing\nconversation\na refreshed status bar'
            self.assertEqual(check([older, new], 101), {})
            output['%1'] += '\nactual output'
            self.assertEqual(check([older, new], 102), {'@1': 102})

    def test_status_replacement_with_new_line_counts_as_activity(self):
        rows = [dict(id='@1', pane='%1')]
        current = ['earlier output', 'working 10%']
        with tempfile.TemporaryDirectory() as root:
            check = lambda now: terminal_activity(rows, lambda *args: '\n'.join(current), 's', 's', root, now)
            self.assertEqual(check(100), {})
            current[:] = ['earlier output', 'working 100%', 'result']
            self.assertEqual(check(101), {'@1': 101})
            current[:] = ['earlier output', 'working done', 'result']
            self.assertEqual(check(102), {'@1': 101})

    def test_repeated_new_line_and_clipped_history_count(self):
        rows = [dict(id='@1', pane='%1')]
        current = [f'line {i}' for i in range(500)]
        with tempfile.TemporaryDirectory() as root:
            check = lambda now: terminal_activity(rows, lambda *args: '\n'.join(current), 's', 's', root, now)
            self.assertEqual(check(100), {})
            current.append(current[-1])
            self.assertEqual(check(101), {'@1': 101})
            current[:] = current[1:] + ['new final line']
            self.assertEqual(check(102), {'@1': 102})
            self.assertEqual(check(103), {'@1': 102})

    def test_real_tmux_capped_history_with_repeated_output(self):
        socket = 'slon-activity-test-' + uuid.uuid4().hex[:8]
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', socket, 'kill-server'], capture_output=True))
        with tempfile.TemporaryDirectory() as root:
            config = Path(root) / 'tmux.conf'
            config.write_text('set-option -g history-limit 30\n')
            subprocess.run(['tmux', '-L', socket, '-f', str(config), 'new-session', '-d',
                            '-s', 'test', '-x', '80', '-y', '10', 'bash --noprofile --norc'], check=True)
            def tmux(*args):
                result = subprocess.run(['tmux', '-L', socket, *args], text=True, capture_output=True, check=True)
                return result.stdout.rstrip('\n')
            def wait_for(text):
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    output = tmux('capture-pane', '-p', '-J', '-S', '-500', '-t', '%0')
                    if text in output.splitlines():
                        return
                    time.sleep(.05)
                self.fail('isolated shell did not produce expected output')
            tmux('send-keys', '-t', 'test', "for i in {1..50}; do echo line-$i; done; echo READY", 'Enter')
            wait_for('line-50')
            rows = [dict(id='@0', pane='%0')]
            self.assertEqual(terminal_activity(rows, tmux, socket, 'test', root, 100), {})
            tmux('send-keys', '-t', 'test', "printf 'duplicate\\nduplicate\\nFINISHED\\n'", 'Enter')
            wait_for('FINISHED')
            self.assertEqual(terminal_activity(rows, tmux, socket, 'test', root, 101), {'@0': 101})
            self.assertEqual(terminal_activity(rows, tmux, socket, 'test', root, 102), {'@0': 101})

    def test_detached_observer_records_output_and_ignores_resize(self):
        socket = 'slon-observer-test-' + uuid.uuid4().hex[:8]
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', socket, 'kill-server'], capture_output=True))
        with tempfile.TemporaryDirectory() as root:
            env = {**os.environ, 'HOME': root, 'SLON_SOCKET': socket, 'SLON_SESSION': 'test'}
            subprocess.run(['tmux', '-L', socket, '-f', '/dev/null', 'new-session', '-d',
                            '-s', 'test', '-x', '80', '-y', '12', 'bash --noprofile --norc'],
                           env=env, check=True)
            subprocess.run([sys.executable, '-c', 'import slon; slon.ensure_tmux_session()'],
                           cwd=Path(__file__).parents[1] / 'server', env=env, check=True)
            cache = Path(root) / '.cache/slon/activity'
            def wait_state(predicate, message):
                deadline = time.monotonic() + 16
                while time.monotonic() < deadline:
                    for path in cache.glob('*.json'):
                        try:
                            state = json.loads(path.read_text())
                        except (OSError, ValueError):
                            continue
                        if predicate(state):
                            return state
                    time.sleep(.1)
                self.fail(message)
            initial = wait_state(lambda s: bool(s.get('panes')), 'observer did not capture detached session')
            subprocess.run(['tmux', '-L', socket, 'send-keys', '-t', 'test',
                            "printf 'SLON_DETACHED_OUTPUT\\n'", 'Enter'], env=env, check=True)
            updated = wait_state(lambda s: bool(s.get('times')), 'detached output was not observed')
            self.assertGreater(updated['checked'], initial['checked'])
            subprocess.run(['tmux', '-L', socket, 'resize-window', '-t', 'test', '-x', '100', '-y', '14'],
                           env=env, check=True)
            resized = wait_state(lambda s: s.get('checked', 0) > updated['checked'],
                                 'observer did not poll after resize')
            self.assertEqual(resized['times'], updated['times'])
