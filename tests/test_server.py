import importlib.util
import base64
import io
import json
import os
from pathlib import Path
import pty
import select
import subprocess
import sys
import tempfile
import termios
import time
import unittest
import uuid
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('slon_server', Path(__file__).parents[1] / 'server/slon.py')
server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(server)


class ServerTest(unittest.TestCase):
    def setUp(self):
        server.SOCKET = 'slon-test-' + uuid.uuid4().hex[:8]
        server.SESSION = 'projects'
        subprocess.run(['tmux', '-L', server.SOCKET, '-f', '/dev/null', 'new-session', '-d', '-s', 'projects', '-n', 'first', 'bash --noprofile --norc'], check=True)
        server.option('@slon_owner', 'test-owner')
        self.first = server.windows()[0]

    def tearDown(self):
        subprocess.run(['tmux', '-L', server.SOCKET, 'kill-server'], capture_output=True)

    def call(self, action, **kw):
        return server.api(dict(action=action, token='test-owner', id=self.first['id'], **kw))

    def test_graphical_environment_includes_desktop_session_for_new_windows(self):
        result = subprocess.CompletedProcess([], 0, stdout=(
            'DISPLAY=:77\nWAYLAND_DISPLAY=wayland-test\nXDG_CURRENT_DESKTOP=GNOME\n'
            'XDG_SESSION_TYPE=wayland\nXDG_SESSION_DESKTOP=gnome\nUNRELATED=private\n'))
        with patch.object(server.subprocess, 'run', return_value=result), patch.object(server, 'tmux') as tmux:
            server.sync_graphical_environment()
        calls = [call.args for call in tmux.call_args_list]
        self.assertIn(('set-environment', '-t', server.SESSION, 'XDG_CURRENT_DESKTOP', 'GNOME'), calls)
        self.assertIn(('set-environment', '-t', server.SESSION, 'XDG_SESSION_TYPE', 'wayland'), calls)
        self.assertFalse(any('UNRELATED' in call for call in calls))

    def test_cold_start_loads_explicit_tmux_configuration(self):
        socket = 'slon-cold-' + uuid.uuid4().hex[:8]
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', socket, 'kill-server'], capture_output=True))
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'tmux.conf'
            config.write_text('set-option -g @slon_test_config loaded\n')
            env = dict(os.environ, SLON_SOCKET=socket, SLON_SESSION='projects', SLON_TMUX_CONFIG=str(config))
            subprocess.run([sys.executable, server.__file__, 'ensure-local'], env=env, check=True)
            result = subprocess.check_output(['tmux', '-L', socket, 'show-options', '-gqv', '@slon_test_config'], text=True)
            self.assertEqual(result.strip(), 'loaded')
            subprocess.run([sys.executable, server.__file__, 'ensure-local'], env=env, check=True)
            self.assertEqual(subprocess.check_output(['tmux', '-L', socket, 'list-windows', '-t', 'projects'], text=True).count('\n'), 1)

    def test_activity_continues_without_any_connected_client(self):
        socket = 'slon-observer-' + uuid.uuid4().hex[:8]
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', socket, 'kill-server'], capture_output=True))
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            config = home / 'tmux.conf'
            config.write_text('set-option -g default-command "bash --noprofile --norc"\n')
            env = dict(os.environ, HOME=str(home), SLON_SOCKET=socket, SLON_SESSION='projects',
                       SLON_TMUX_CONFIG=str(config))
            subprocess.run([sys.executable, server.__file__, 'ensure-local'], env=env, check=True)
            activity_dir = home / '.cache/slon/activity'
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and not list(activity_dir.glob('*.json')):
                time.sleep(.1)
            snapshots = list(activity_dir.glob('*.json'))
            self.assertEqual(len(snapshots), 1, 'background observer did not start')
            window = subprocess.check_output(['tmux', '-L', socket, 'display-message', '-p', '-t',
                                              'projects', '#{window_id}'], text=True).strip()
            # Only this isolated shell receives input. No SLON client is running.
            subprocess.run(['tmux', '-L', socket, 'send-keys', '-t', 'projects',
                            "printf 'observer-test-line\\n'", 'Enter'], check=True)
            deadline = time.monotonic() + 12
            activity = {}
            while time.monotonic() < deadline:
                activity = json.loads(snapshots[0].read_text()).get('times', {})
                if window in activity:
                    break
                time.sleep(.2)
            self.assertIn(window, activity)
            self.assertGreaterEqual(activity[window], int(time.time()) - 12)

    def test_phone_cold_start_creates_one_configured_session(self):
        socket = 'slon-phone-cold-' + uuid.uuid4().hex[:8]
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', socket, 'kill-server'], capture_output=True))
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'tmux.conf'
            config.write_text('set-option -g @slon_test_config phone-loaded\n')
            request = base64.urlsafe_b64encode(json.dumps({'action': 'list'}).encode()).decode()
            env = dict(os.environ, SLON_SOCKET=socket, SLON_SESSION='projects',
                       SLON_TMUX_CONFIG=str(config), SSH_ORIGINAL_COMMAND='api ' + request)
            processes = [subprocess.Popen([sys.executable, server.__file__], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
            for process in processes:
                stdout, stderr = process.communicate(timeout=20)
                self.assertEqual(process.returncode, 0, stderr)
                self.assertIn('result', json.loads(stdout))
            option = subprocess.check_output(['tmux', '-L', socket, 'show-options', '-gqv', '@slon_test_config'], text=True)
            self.assertEqual(option.strip(), 'phone-loaded')
            windows = subprocess.check_output(['tmux', '-L', socket, 'list-windows', '-t', 'projects'], text=True)
            self.assertEqual(windows.count('\n'), 1)

    def test_only_obsolete_tui_hooks_are_removed(self):
        legacy = 'run-shell -b "/usr/bin/python3 /tmp/slon/desktop/gui/tui_policy.py detached #{client_tty}"'
        other = 'run-shell "true"'
        server.tmux('set-hook', '-g', 'client-detached[87]', legacy)
        server.tmux('set-hook', '-g', 'client-detached[88]', other)
        server.tmux('set-hook', '-t', server.SESSION, 'client-attached[89]',
                    'run-shell -b "/usr/bin/python3 /tmp/slon/desktop/gui/tui_policy.py attached #{client_tty}"')
        env = dict(os.environ, SLON_SOCKET=server.SOCKET, SLON_SESSION=server.SESSION)
        env.pop('SSH_ORIGINAL_COMMAND', None)
        subprocess.run([sys.executable, server.__file__, 'ensure-local'], env=env, check=True)
        global_hooks = server.tmux('show-hooks', '-g')
        session_hooks = server.tmux('show-hooks', '-t', server.SESSION)
        self.assertNotIn('client-detached[87]', global_hooks)
        self.assertIn('client-detached[88]', global_hooks)
        self.assertNotIn('client-attached[89]', session_hooks)
        self.assertEqual(len(server.windows(False)), 1)
        server.cleanup_legacy_hooks()

    def test_windows_include_activity_timestamp(self):
        activity = self.first['lastActivity']
        self.assertIsInstance(activity, int)
        # A shell has no identifiable conversation or message timestamp.
        self.assertEqual(activity, 0)
        self.assertLessEqual(activity, int(time.time()))

    def test_chat_redraw_does_not_override_messages_or_input(self):
        wid = self.first['id']
        with patch.object(server, 'codex_activity', return_value={wid: 100}), \
             patch.object(server, 'terminal_activity', return_value={wid: 200}):
            self.assertEqual(server.windows()[0]['lastActivity'], 100)
            server.tmux('set-option', '-w', '-t', wid, '@slon_input_activity', '150.5')
            self.assertEqual(server.windows()[0]['lastActivity'], 150.5)
            server.tmux('split-window', '-d', '-t', wid, 'sleep 30')
            self.assertEqual(server.windows()[0]['lastActivity'], 200)

    def test_activity_in_a_nonselected_pane_counts_for_its_window(self):
        pane = server.tmux('split-window', '-d', '-P', '-F', '#{pane_id}',
                           '-t', self.first['pane'], 'bash --noprofile --norc')
        row = server.windows(False, include_panes=True)[0]
        self.assertNotEqual(row['pane'], pane)
        self.assertEqual(set(row['activityPanes']), {row['pane'], pane})
        original = server.terminal_activity
        now = [100]
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(server, 'codex_activity', return_value={}), \
             patch.object(server, 'terminal_activity',
                          side_effect=lambda rows, tmux, socket, session, **kwargs:
                          original(rows, tmux, socket, session, directory, now[0], **kwargs)):
            self.assertEqual(server.windows()[0]['lastActivity'], 0)
            server.tmux('select-pane', '-t', pane)
            now[0] = 101
            self.assertEqual(server.windows()[0]['lastActivity'], 0)
            server.tmux('select-pane', '-t', row['pane'])
            server.tmux('send-keys', '-t', pane, "printf 'SLON_BACKGROUND_PANE\\n'", 'Enter')
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if 'SLON_BACKGROUND_PANE' in server.tmux('capture-pane', '-p', '-t', pane).splitlines():
                    break
                time.sleep(.05)
            else:
                self.fail('Inactive pane did not produce output')
            now[0] = 102
            self.assertEqual(server.windows()[0]['lastActivity'], 102)
            self.assertNotIn('activityPanes', server.api({'action': 'list'})['windows'][0])

    def test_codex_integration_failure_does_not_break_windows(self):
        with patch.object(server, 'codex_activity', side_effect=RuntimeError('unsupported schema')), \
             patch.object(server, 'terminal_activity', return_value={self.first['id']: 123}):
            row = server.windows()[0]
            self.assertEqual(row['id'], self.first['id'])
            self.assertEqual(row['lastActivity'], 123)

    def test_list_supplies_only_authenticated_phones_saved_relay_route(self):
        from devices import DeviceRegistry
        from relay_config import DEFAULT
        from test_device_relay import key, ROUTE
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registry = DeviceRegistry(root / '.local/state/slon/devices.json')
            phone = registry.add('Phone', key(9))
            registry.set_route(phone['id'], DEFAULT, ROUTE)
            auth = root / 'auth'
            auth.write_text('publickey ' + key(9) + '\n')
            with patch.dict(os.environ, {'HOME': directory, 'SSH_USER_AUTH': str(auth)}), \
                 patch.object(server, 'local_route', return_value={'addresses': ['192.168.1.2'], 'port': 2223}):
                result = server.api({'action': 'list'})
                self.assertEqual(result['phoneRoute'], ROUTE)
                self.assertEqual(result['phoneLocal'], {'addresses': ['192.168.1.2'], 'port': 2223})
                auth.write_text('publickey ' + key(10) + '\n')
                result = server.api({'action': 'list'})
                self.assertNotIn('phoneRoute', result)
                self.assertNotIn('phoneLocal', result)

    def test_terminal_input_activity_requires_owner_and_updates_window(self):
        with self.assertRaises(ValueError):
            server.api(dict(action='input-activity', token='wrong', id=self.first['id']))
        self.call('input-activity')
        self.assertGreaterEqual(server.windows()[0]['lastActivity'], int(time.time()) - 1)

    def test_new_tab_starts_with_current_activity_and_navigation_does_not_change_it(self):
        first = self.first['id']
        before = time.time() - .5
        server.tmux('set-option', '-w', '-t', first, '@slon_input_activity', str(before))
        with patch.object(server, 'sync_graphical_environment'), \
             patch.object(server, 'terminal_activity', return_value={}), \
             patch.object(server, 'codex_activity', return_value={}):
            created = self.call('new')['id']
            rows = {row['id']: row for row in server.windows()}
            timestamp = rows[created]['lastActivity']
            self.assertGreater(timestamp, rows[first]['lastActivity'])
            self.assertGreaterEqual(timestamp, before + .5)
            server.api(dict(action='select', token='test-owner', id=first))
            server.api(dict(action='select', token='test-owner', id=created))
            self.assertEqual(next(row['lastActivity'] for row in server.windows() if row['id'] == created), timestamp)

    def test_preview_cancel_restores_window_and_commit_updates_recent(self):
        first = self.first['id']
        second = server.tmux('new-window', '-d', '-P', '-F', '#{window_id}', '-t', 'projects:')
        hook = Path(server.__file__).resolve().parent / 'ack-notification.py'
        server.tmux('set-hook', '-t', server.SESSION, 'session-window-changed',
                    f'''run-shell "{hook} '#{{session_id}}' '#{{window_id}}' '#{{socket_path}}'"''')
        server.option('@agent_recent_windows', json.dumps([first]))
        server.option('@slon_history', json.dumps([[first], 0]))
        self.call('preview-start')
        server.api(dict(action='preview-select', token='test-owner', id=second))
        self.assertEqual(next(r['id'] for r in server.windows() if r['active']), second)
        self.call('preview-end', name='cancel')
        time.sleep(.3)
        self.assertEqual(next(r['id'] for r in server.windows() if r['active']), first)
        self.assertEqual(json.loads(server.option('@agent_recent_windows')), [first])
        self.assertEqual(json.loads(server.option('@slon_history')), [[first], 0])
        self.assertNotEqual(server.option('@agent_preview'), '1')
        self.call('preview-start')
        server.api(dict(action='preview-select', token='test-owner', id=second))
        server.api(dict(action='preview-end', token='test-owner', id=second, name='commit'))
        self.assertEqual(next(r['id'] for r in server.windows() if r['active']), second)
        self.assertEqual(json.loads(server.option('@agent_recent_windows'))[0], second)

    def test_close_selects_next_then_previous_at_end(self):
        second, third = [server.tmux('new-window', '-d', '-P', '-F', '#{window_id}',
                                    '-t', 'projects:') for _ in range(2)]
        server.tmux('select-window', '-t', second)
        server.api(dict(action='close', token='test-owner', id=second))
        self.assertEqual(next(r['id'] for r in server.windows() if r['active']), third)
        server.api(dict(action='close', token='test-owner', id=third))
        self.assertEqual(next(r['id'] for r in server.windows() if r['active']), self.first['id'])

    def test_close_background_window_keeps_active_window(self):
        second, third = [server.tmux('new-window', '-d', '-P', '-F', '#{window_id}',
                                    '-t', 'projects:') for _ in range(2)]
        server.tmux('select-window', '-t', second)
        server.api(dict(action='close', token='test-owner', id=third))
        self.assertEqual(next(r['id'] for r in server.windows() if r['active']), second)

    def test_visit_history_is_shared_with_desktop_switches(self):
        hook = Path(server.__file__).resolve().parent / 'ack-notification.py'
        server.tmux('set-hook', '-t', server.SESSION, 'session-window-changed',
                    f"""run-shell "{hook} '#{{session_id}}' '#{{window_id}}' '#{{socket_path}}'" """.strip())
        first = self.first['id']
        server.option('@agent_recent_windows', json.dumps([first]))
        second, third = [
            server.tmux('new-window', '-d', '-P', '-F', '#{window_id}', '-t', 'projects:')
            for _ in range(2)
        ]
        server.tmux('select-window', '-t', 'projects:' + second)
        server.api(dict(action='select', token='test-owner', id=third))
        self.assertEqual(self.call('list')['history'], dict(back=True, forward=False))
        with self.assertRaises(ValueError):
            server.api(dict(action='history-back', token='different-device'))
        server.option('@slon_device', 'desktop')
        subprocess.run(
            [sys.executable, server.__file__, 'history-back'],
            env=dict(os.environ, SLON_SOCKET=server.SOCKET, SLON_SESSION=server.SESSION),
            check=True,
        )
        self.assertEqual(server.tmux('display-message', '-p', '-t', 'projects:', '#{window_id}'), second)
        server.option('@slon_device', 'mobile')
        self.assertTrue(self.call('list')['history']['forward'])
        server.tmux('kill-window', '-t', third)
        self.assertFalse(self.call('list')['history']['forward'])
        self.call('history-back')
        self.assertEqual(server.tmux('display-message', '-p', '-t', 'projects:', '#{window_id}'), first)
        self.call('history-forward')
        self.assertEqual(server.tmux('display-message', '-p', '-t', 'projects:', '#{window_id}'), second)
        self.call('history-back')
        fourth = server.tmux('new-window', '-P', '-F', '#{window_id}', '-t', 'projects:')
        self.assertNotEqual(fourth, first)
        self.assertFalse(self.call('list')['history']['forward'])

    def test_image_upload_requires_owner_and_valid_size(self):
        with self.assertRaises(ValueError):
            server.image_upload(dict(token='wrong', size=10), io.BytesIO(b''))
        for size in (0, -1, 21 * 1024 * 1024, '10'):
            with self.assertRaises(ValueError):
                server.image_upload(dict(token='test-owner', size=size,
                                         id=self.first['id']), io.BytesIO(b''))

    def test_image_upload_rejects_truncated_and_non_png(self):
        for data in (b'not a png', b'\x89PNG\r\n\x1a\n'):
            with self.assertRaises(ValueError):
                server.image_upload(dict(token='test-owner', size=100,
                                         id=self.first['id']), io.BytesIO(data))

    def test_image_upload_pastes_into_original_pane(self):
        data = b'\x89PNG\r\n\x1a\n' + b'test'
        original_run = subprocess.run
        copied = []
        def run(args, **kwargs):
            if args[0] == 'systemctl':
                return subprocess.CompletedProcess(args, 0, 'WAYLAND_DISPLAY=wayland-0', '')
            if args[0] == 'wl-copy':
                self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
                self.assertEqual(kwargs['stdout'], subprocess.DEVNULL)
                copied.append(kwargs['input'])
                return subprocess.CompletedProcess(args, 0, b'', b'')
            return original_run(args, **kwargs)
        with patch.object(server.subprocess, 'run', side_effect=run), \
             patch.object(server, 'tmux', wraps=server.tmux) as calls:
            result = server.image_upload(dict(token='test-owner', size=len(data),
                                             id=self.first['id']), io.BytesIO(data))
            self.assertTrue(result['ok'])
            self.assertEqual(copied, [data])
            calls.assert_any_call('send-keys', '-t', self.first['pane'], 'C-v')

    def test_image_upload_x11(self):
        data = b'\x89PNG\r\n\x1a\n' + b'test'
        original_run = subprocess.run
        copied = []
        def run(args, **kwargs):
            if args[0] == 'systemctl':
                return subprocess.CompletedProcess(args, 0, 'DISPLAY=:1\nXDG_SESSION_TYPE=x11', '')
            if args[0] == 'xclip':
                self.assertEqual(args[1:], ['-selection', 'clipboard', '-t', 'image/png', '-i'])
                self.assertEqual(kwargs['stderr'], subprocess.DEVNULL)
                self.assertEqual(kwargs['stdout'], subprocess.DEVNULL)
                copied.append(kwargs['input'])
                return subprocess.CompletedProcess(args, 0, b'', b'')
            return original_run(args, **kwargs)
        with patch.object(server.subprocess, 'run', side_effect=run), \
             patch.object(server, 'tmux', wraps=server.tmux) as calls:
            result = server.image_upload(dict(token='test-owner', size=len(data),
                                             id=self.first['id']), io.BytesIO(data))
            self.assertTrue(result['ok'])
            self.assertEqual(copied, [data])
            calls.assert_any_call('send-keys', '-t', self.first['pane'], 'C-v')

    def test_dictation_queues_the_complete_draft_before_acknowledging(self):
        words = 'Первая фраза и последние слова'
        data = words.encode()
        request = dict(token='test-owner', id=self.first['id'], size=len(data))
        with self.assertRaises(ValueError):
            server.paste_upload(request, io.BytesIO(data[:-1]))
        self.assertTrue(server.paste_upload(request, io.BytesIO(data))['ok'])
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if words in server.tmux('capture-pane', '-p', '-t', self.first['pane']):
                break
            time.sleep(.02)
        else:
            self.fail('The complete text was not pasted into the pane')
        with self.assertRaises(ValueError):
            server.paste_upload(dict(request, id='@999'), io.BytesIO(data))

    def test_recognizer_receives_the_complete_audio_from_the_owner(self):
        audio = b'\0\0\0\x18ftypM4A recorded audio including the last bytes'
        request = dict(token='test-owner', size=len(audio))
        with self.assertRaises(ValueError):
            server.transcribe_upload(dict(request, token='wrong'), io.BytesIO(audio))
        with self.assertRaises(ValueError):
            server.transcribe_upload(request, io.BytesIO(audio[:-1]))
        with patch.object(server, '_recognize_dictate', return_value='  Начало и конец  ') as recognize:
            self.assertEqual(server.transcribe_upload(request, io.BytesIO(audio)),
                             {'text': 'Начало и конец'})
            recognize.assert_called_once_with(audio)

    def test_dictation_reports_shared_recognizer_errors(self):
        audio = b'\0\0\0\x18ftypM4A recorded audio'
        request = dict(token='test-owner', size=len(audio))
        with patch.object(server, '_recognize_dictate', side_effect=RuntimeError('нет модели')):
            with self.assertRaisesRegex(RuntimeError, 'нет модели'):
                server.transcribe_upload(request, io.BytesIO(audio))
        for transcript in ('', '  ', None):
            with patch.object(server, '_recognize_dictate', return_value=transcript):
                with self.assertRaisesRegex(ValueError, 'Речь в записи не распознана'):
                    server.transcribe_upload(request, io.BytesIO(audio))

    def test_dictation_calls_headless_desktop_command_and_cleans_audio(self):
        audio = b'\0\0\0\x18ftypM4A complete recording'
        paths = []
        original = subprocess.Popen
        def start(args, **kwargs):
            self.assertEqual(args[:2], [str(Path(server.__file__).resolve().with_name('speech.py')), 'transcribe'])
            recording = Path(args[2])
            self.assertEqual(recording.read_bytes(), audio)
            self.assertEqual(kwargs['env']['TMPDIR'], str(recording.parent))
            paths.append(recording)
            return original([sys.executable, '-c', 'print("общий текст")'], **kwargs)
        with patch.object(server.Path, 'is_file', return_value=True), \
             patch.object(server.subprocess, 'Popen', side_effect=start):
            self.assertEqual(server._recognize_dictate(audio).strip(), 'общий текст')
        self.assertFalse(paths[0].exists())

    def test_dictation_deadline_stops_the_whole_worker_group(self):
        from unittest.mock import Mock
        process = Mock(pid=123456)
        process.communicate.side_effect = [subprocess.TimeoutExpired('dictate', 95), ('', '')]
        process.poll.return_value = None
        with patch.object(server.Path, 'is_file', return_value=True), \
             patch.object(server.subprocess, 'Popen', return_value=process), \
             patch.object(server.os, 'killpg') as kill:
            with self.assertRaisesRegex(RuntimeError, '95 секунд'):
                server._recognize_dictate(b'audio')
        kill.assert_called_once_with(process.pid, server.signal.SIGKILL)
        self.assertEqual(process.communicate.call_count, 2)

    def test_remote_environment_repaired_for_new_windows(self):
        server.tmux('set-environment', '-u', '-t', 'projects', 'DISPLAY')
        original_run = subprocess.run
        def run(args, **kwargs):
            if args[0] == 'systemctl':
                return subprocess.CompletedProcess(args, 0,
                    'DISPLAY=:91\nWAYLAND_DISPLAY=wayland-test\nXAUTHORITY=/test/auth\nSECRET=excluded\n', '')
            return original_run(args, **kwargs)
        with patch.object(server.subprocess, 'run', side_effect=run):
            self.call('new')
        self.assertEqual(server.tmux('show-environment', '-t', 'projects', 'DISPLAY'), 'DISPLAY=:91')
        self.assertEqual(server.tmux('show-environment', '-t', 'projects', 'XAUTHORITY'), 'XAUTHORITY=/test/auth')
        self.assertNotIn('SECRET=excluded', server.tmux('show-environment', '-t', 'projects'))

    def test_metadata_and_mutations(self):
        name = '✳ S — $(touch /should-never-exist)'
        self.call('rename', name=name)
        self.assertEqual(server.windows()[0]['title'], name)
        self.assertTrue(server.windows()[0]['manual'])
        created = self.call('new')['id']
        self.assertNotEqual(created, self.first['id'])
        self.call('select')
        self.assertTrue(next(w for w in server.windows() if w['id'] == self.first['id'])['active'])
        self.call('close')
        self.assertEqual(len(server.windows()), 1)

    def test_unassigned_windows_follow_cwd_without_inheriting_project_tags(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / '_environment'
            folder.mkdir()
            ids = [server.tmux('new-window', '-d', '-P', '-F', '#{window_id}',
                               '-t', 'projects:', '-c', str(folder), 'bash --noprofile --norc')
                   for _ in range(2)]
            server.tmux('set-option', '-w', '-t', ids[0], '@tabby_group', 'Default')
            server.tmux('set-option', '-w', '-t', ids[0], '@tabby_appearance_key', '/old')
            server.option('@tabby_project_tag_keys', json.dumps({'_environment': '/other/_environment'}))
            with patch.object(server, 'read_project_tags', return_value={'/other/_environment': 'red'}):
                rows = {r['id']: r for r in self.call('list')['windows']}
            for wid in ids:
                self.assertEqual(rows[wid]['group'], '_environment')
                self.assertEqual(rows[wid]['path'], str(folder))
                self.assertEqual(rows[wid]['tag'], '')
                self.assertFalse(rows[wid]['canTag'])
            server.tmux('set-option', '-w', '-t', self.first['id'], '@tabby_group', '_environment')
            rows = {r['id']: r for r in self.call('list')['windows']}
            self.assertEqual(rows[self.first['id']]['group'], '_environment')
            self.assertEqual(rows[ids[0]]['group'], str(folder))

    def test_folder_names_are_disambiguated_only_while_needed(self):
        rows = [dict(group='Default', cwd=path) for path in ('/a/demo', '/b/demo', '/', '')]
        server.group_default_windows(rows)
        self.assertEqual([r['group'] for r in rows], ['/a/demo', '/b/demo', '/', 'Default'])

    def test_project_tags_share_tabby_state_without_claiming_terminal(self):
        server.tmux('set-option', '-w', '-t', self.first['id'], '@tabby_group', 'Parent')
        keys = {'Parent': '/projects/parent', 'Child': '/projects/parent/child'}
        server.option('@tabby_project_tag_keys', json.dumps(keys))
        with tempfile.TemporaryDirectory() as directory:
            tags = Path(directory) / 'project-tags.json'
            tags.write_text(json.dumps({keys['Parent']: 'blue', keys['Child']: 'red'}))
            with patch.object(server, 'PROJECT_TAGS_PATH', tags):
                row = server.api({'action': 'list'})['windows'][0]
                self.assertTrue(row['canTag'])
                self.assertEqual(row['tag'], 'blue')
                for name, color in ((keys['Parent'], 'green'), ('Parent', 'other')):
                    with self.assertRaises(ValueError):
                        server.api(dict(action='project-tag', name=name, tag=color))
                server.api(dict(action='project-tag', name='Parent', tag='green'))
                self.assertEqual(json.loads(tags.read_text()),
                                 {keys['Parent']: 'green', keys['Child']: 'red'})
                server.api(dict(action='project-tag', name='Parent', tag=''))
                self.assertEqual(json.loads(tags.read_text()), {keys['Child']: 'red'})
                self.assertEqual(server.api({'action': 'list'})['windows'][0]['tag'], '')
                self.assertEqual(server.option('@slon_owner'), 'test-owner')

    def test_project_hierarchy_uses_group_path_instead_of_appearance_path(self):
        server.tmux('set-option', '-w', '-t', self.first['id'], '@tabby_group', 'Child')
        server.tmux('set-option', '-w', '-t', self.first['id'],
                    '@tabby_appearance_key', '/projects/parent')
        server.option('@tabby_project_tag_keys', json.dumps({
            'Parent': '/projects/parent',
            'Child': '/projects/parent/child',
        }))
        row = server.api({'action': 'list'})['windows'][0]
        self.assertEqual(row['path'], '/projects/parent/child')

    def test_memory_action_targets_the_requested_window_without_taking_control(self):
        original = subprocess.run
        calls = []

        def run(args, **kwargs):
            if len(args) > 1 and args[1].endswith('server/memory.py'):
                calls.append((args, kwargs['env']['TMUX']))
                return subprocess.CompletedProcess(args, 0, '', '')
            return original(args, **kwargs)

        with patch.object(server.subprocess, 'run', side_effect=run):
            for action in ('sleep', 'wake'):
                server.api(dict(action=action, id=self.first['id']))
            with self.assertRaises(ValueError):
                server.api(dict(action='sleep', id='@999999'))
        self.assertEqual([args[2:] for args, _ in calls],
                         [['sleep', self.first['id']], ['wake', self.first['id']]])
        self.assertTrue(all(server.SOCKET in socket for _, socket in calls))
        self.assertEqual(server.option('@slon_owner'), 'test-owner')

    def test_chat_tags_belong_to_one_window_without_claiming_terminal(self):
        other = server.tmux('new-window', '-d', '-P', '-F', '#{window_id}',
                            '-n', self.first['title'], 'bash --noprofile --norc')
        helper = server.tmux('new-window', '-d', '-P', '-F', '#{window_id}',
                             '-n', '_tabby_test', 'sleep 120')
        tag = dict(action='chat-tag', id=self.first['id'], tag='purple')
        for invalid in (dict(tag, id=helper), dict(tag, tag='other'), dict(tag, tag=None)):
            with self.assertRaises(ValueError):
                server.api(invalid)
        server.api(tag)
        self.call('rename', name='Renamed')
        rows = {row['id']: row for row in server.api({'action': 'list'})['windows']}
        self.assertEqual(rows[self.first['id']]['chatTag'], 'purple')
        self.assertEqual(rows[other]['chatTag'], '')
        self.assertEqual(rows[self.first['id']]['tag'], '')
        server.api(dict(tag, tag=''))
        server.api(dict(tag, tag=''))
        row = next(row for row in server.windows() if row['id'] == self.first['id'])
        self.assertEqual(row['chatTag'], '')
        self.assertEqual(server.option('@slon_owner'), 'test-owner')

    def test_monitor_leaves_single_and_already_zoomed_panes_alone(self):
        for split in (False, True):
            if split:
                server.tmux('split-window', '-d', '-t', self.first['id'], 'sleep 120')
                server.prepare_window(self.first)
            with patch.object(server, 'tmux', wraps=server.tmux) as commands:
                server.prepare_window(self.first)
            for call in commands.call_args_list:
                self.assertNotIn(call.args[0], ('select-pane', 'resize-pane'))

    def test_select_hides_sidebar_before_switch(self):
        server.tmux('split-window', '-d', '-t', self.first['id'], 'sleep 120')
        server.tmux('new-window', '-n', 'other', 'bash --noprofile --norc')
        original = server.tmux
        checked = []

        def observe(*args):
            if args[0] == 'select-window':
                checked.append(original('display-message', '-p', '-t', self.first['id'], '#{window_zoomed_flag}'))
            return original(*args)

        with patch.object(server, 'tmux', side_effect=observe):
            self.call('select')
            self.call('select')
        self.assertEqual(checked, ['1', '1'])
        self.assertEqual(server.tmux('display-message', '-p', '-t', self.first['id'], '#{window_zoomed_flag}'), '1')

    def test_mobile_sidebar_width_is_not_kept_on_desktop(self):
        server.tmux('set-option', '-g', '@tabby_sidebar_width', '38')
        pane = server.tmux('split-window', '-d', '-h', '-l', '38', '-P', '-F', '#{pane_id}',
                           'sleep 120 # render sidebar')
        server.save_sidebar_width()
        server.tmux('set-option', '-g', '@tabby_sidebar_width', '12')
        server.tmux('resize-pane', '-t', pane, '-x', '12')
        server.restore_sidebar_width()
        self.assertEqual(server.tmux('show-options', '-gqv', '@tabby_sidebar_width'), '38')
        self.assertEqual(server.tmux('display-message', '-p', '-t', pane, '#{pane_width}'), '38')
        self.assertEqual(server.option('@slon_sidebar_width'), '')

    def test_wrong_owner_and_last_window(self):
        with self.assertRaises(ValueError):
            server.api(dict(action='close', token='other', id=self.first['id']))
        with self.assertRaises(ValueError):
            self.call('close')
        with self.assertRaises(ValueError):
            self.call('rename', name='bad\nname')

    def test_raw_application_title_and_sidebar_filter(self):
        pane = server.tmux('split-window', '-d', '-P', '-F', '#{pane_id}', 'sleep 120')
        deadline = time.monotonic() + 3
        while server.tmux('display-message', '-p', '-t', pane, '#{pane_current_command}') != 'sleep' and time.monotonic() < deadline:
            time.sleep(.02)
        server.tmux('select-pane', '-t', pane, '-T', '✳ Original 🤖 title | app')
        server.tmux('select-pane', '-t', pane)
        self.assertEqual(server.windows()[0]['title'], '✳ Original 🤖 title | app')

    def test_mobile_detaches_display_preserves_process_and_restores_zoom(self):
        server.option('@slon_owner', '')
        pane = server.tmux('split-window', '-d', '-P', '-F', '#{pane_id}', 'bash --noprofile --norc')
        pid = int(server.tmux('display-message', '-p', '-t', pane, '#{pane_pid}'))
        server.tmux('set-hook', '-t', 'projects', 'client-attached', 'set-option -F -t projects @zoom_at_attach "#{window_zoomed_flag}"')
        master, slave = pty.openpty()
        termios.tcsetwinsize(slave, (24, 80))
        env = dict(os.environ, SLON_SOCKET=server.SOCKET, SLON_SESSION='projects', TERM='xterm-256color')
        process = subprocess.Popen(['python3', str(Path(__file__).parents[1] / 'server/slon.py'), 'terminal', 'test-mobile-owner-123'], stdin=slave, stdout=slave, stderr=slave, env=env, start_new_session=True)
        os.close(slave)
        try:
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if server.tmux('display-message', '-p', '#{window_zoomed_flag}') == '1':
                    break
                time.sleep(.1)
            self.assertEqual(server.tmux('display-message', '-p', '#{window_zoomed_flag}'), '1')
            deadline = time.monotonic() + 3
            while not server.option('@zoom_at_attach') and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertEqual(server.option('@zoom_at_attach'), '1')
            active_pane = server.windows()[0]['pane']
            server.tmux('send-keys', '-t', active_pane, '-l',
                        r"printf '\033]8;;https://example.com/test\033\\SLON link\033]8;;\033\\\n'")
            server.tmux('send-keys', '-t', active_pane, 'Enter')
            data = bytearray()
            deadline = time.monotonic() + 3
            while b';https://example.com/test\x1b\\SLON link' not in data:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([master], [], [], remaining)[0]:
                    self.fail(f'Mobile tmux client did not receive the OSC 8 link: {bytes(data[-2000:])!r}')
                data.extend(os.read(master, 8192))
            process.terminate()
            process.wait(timeout=10)
            os.kill(pid, 0)
            self.assertEqual(server.option('@slon_owner'), '')
            self.assertEqual(server.tmux('display-message', '-p', '#{window_zoomed_flag}'), '0')
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            os.close(master)

    def test_desktop_can_take_back_control(self):
        server.option('@slon_owner', '')
        env = dict(os.environ, SLON_SOCKET=server.SOCKET, SLON_SESSION='projects', TERM='xterm-256color')
        mobile_master, mobile_slave = pty.openpty()
        desktop_master, desktop_slave = pty.openpty()
        mobile = subprocess.Popen(['python3', str(Path(__file__).parents[1] / 'server/slon.py'), 'terminal', 'test-mobile-owner-456'], stdin=mobile_slave, stdout=mobile_slave, stderr=mobile_slave, env=env, start_new_session=True)
        desktop = None
        try:
            deadline = time.monotonic() + 5
            while not server.tmux('list-clients') and time.monotonic() < deadline:
                time.sleep(.1)
            # The same attach command used by the existing desktop/SSH launcher.
            desktop = subprocess.Popen(['tmux', '-L', server.SOCKET, 'attach', '-t', 'projects'], stdin=desktop_slave, stdout=desktop_slave, stderr=desktop_slave, env=env, start_new_session=True)
            mobile.wait(timeout=8)
            self.assertEqual(server.option('@slon_owner'), '')
            self.assertIsNone(desktop.poll())
            self.assertEqual(len(server.tmux('list-clients').splitlines()), 1)
        finally:
            for process in (mobile, desktop):
                if process and process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)
            for fd in (mobile_master, mobile_slave, desktop_master, desktop_slave):
                os.close(fd)


if __name__ == '__main__':
    unittest.main()
