"""Small end-to-end GTK/X11 test; run under xvfb-run, on an isolated tmux socket."""
import ctypes
import copy
import fcntl
import os
from pathlib import Path
import json
import socket
import shlex
import subprocess
import struct
import tempfile
import termios
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ['AGENT_GUI_SOCKET'] = 'slon-native-gui-test'
os.environ['SLON_SOCKET'] = 'slon-native-gui-test'
os.environ['AGENT_GUI_TERMINAL_COMMAND'] = '/usr/bin/python3 ' + str(
    Path(__file__).resolve().parents[2] / 'server/slon.py') + ' desktop'

import native
from gi.repository import Gdk, Gio, GLib, Gtk


def tmux(*args):
    return subprocess.run(['tmux', '-L', 'slon-native-gui-test', *args],
                          text=True, capture_output=True, check=True).stdout


class NativeGuiTest(unittest.TestCase):
    def test_ctrl_tab_follows_sidebar_order_with_rapid_keypresses(self):
        subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True)
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'cat')
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'],
                                               capture_output=True))
        first = tmux('display-message', '-p', '-t', 'projects', '#{window_id}').strip()
        second = tmux('new-window', '-d', '-t', 'projects:', '-P', '-F', '#{window_id}', 'cat').strip()
        third = tmux('new-window', '-d', '-t', 'projects:', '-P', '-F', '#{window_id}', 'cat').strip()
        for window, group in [(first, 'Z'), (second, 'A'), (third, 'M')]:
            tmux('set-window-option', '-t', window, '@tabby_group', group)
        with tempfile.TemporaryDirectory(prefix='sidebar-order-', dir=Path.home() / '.cache/agent-terminal') as directory:
            env = mock.patch.dict(os.environ, {
                'AGENT_GUI_TERMINAL_COMMAND': 'tmux -L slon-native-gui-test attach-session -t projects',
                'TABBY_CONFIG_DIR': directory,
                'TABBY_STATE_DIR': directory,
            })
            with env:
                app = native.Window()
                result = {}
                def current():
                    tty = os.ptsname(app.terminal.get_pty().get_fd())
                    return tmux('display-message', '-c', tty, '-p', '#{window_id}').strip()
                def key(shift=False):
                    flags = Gdk.ModifierType.CONTROL_MASK
                    if shift:
                        flags |= Gdk.ModifierType.SHIFT_MASK
                    app.on_key(app, SimpleNamespace(state=flags, keyval=Gdk.KEY_Tab, hardware_keycode=23))
                def first_key():
                    result['initial'] = current()
                    key()
                    return False
                def rapid():
                    result['first'] = current()
                    key()
                    key()
                    return False
                def reverse():
                    result['rapid'] = current()
                    key(shift=True)
                    return False
                def finish():
                    result['reverse'] = current()
                    app.close()
                    return False
                GLib.timeout_add(900, first_key)
                GLib.timeout_add(1600, rapid)
                GLib.timeout_add(2500, reverse)
                GLib.timeout_add(3300, finish)
                Gtk.main()
        self.assertEqual(result['initial'], first)
        self.assertEqual(result['first'], second)
        self.assertEqual(result['rapid'], first)
        self.assertEqual(result['reverse'], third)

    def test_keyboard_navigation_refreshes_sidebar_without_waiting_for_poll(self):
        subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True)
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'cat')
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'],
                                               capture_output=True))
        app = native.Window()
        app.cycle_sidebar_window = lambda *_args: None
        result = {}
        snapshot = mock.patch.object(native.model, 'snapshot')
        fake_snapshot = snapshot.start()
        self.addCleanup(snapshot.stop)

        def switch():
            GLib.source_remove(app.refresh_timer)
            app.refresh_timer = None
            state = native.model.parse_state('', '')
            state.update({'groups': [{'name': 'Проект', 'path': '', 'depth': 0,
                                      'collapsed': False, 'tag': '', 'windows': [
                                          {'id': '@0', 'title': 'Первая', 'active': True,
                                           'attention': False, 'sleeping': False, 'tag': ''},
                                          {'id': '@1', 'title': 'Вторая', 'active': False,
                                           'attention': False, 'sleeping': False, 'tag': ''}]}],
                          'sidebar_hidden': False})
            app.apply_state(state)
            updated = copy.deepcopy(state)
            updated['groups'][0]['windows'][0]['active'] = False
            updated['groups'][0]['windows'][1]['active'] = True
            fake_snapshot.return_value = updated
            app.on_key(app, SimpleNamespace(state=Gdk.ModifierType.CONTROL_MASK,
                                           keyval=Gdk.KEY_Tab, hardware_keycode=23))
            return False

        def check():
            result['active'] = app.followed_window
            result['updated'] = app.active_row is not None and app.active_row.get_style_context().has_class('tab-active')
            app.close()
            return False

        GLib.timeout_add(300, switch)
        GLib.timeout_add(550, check)
        Gtk.main()
        self.assertEqual(result['active'], '@1')
        self.assertTrue(result['updated'])

    def test_sidebar_is_independent_and_width_persists(self):
        subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True)
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'cat')
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True))
        with tempfile.TemporaryDirectory(prefix='sidebar-test-', dir=Path.home() / '.cache/agent-terminal') as temporary:
            os.environ['AGENT_GUI_WIDTH_FILE'] = str(Path(temporary) / 'width')
            self.addCleanup(os.environ.pop, 'AGENT_GUI_WIDTH_FILE', None)
            app = native.Window()
            result = {}
            def drag():
                result['initial'] = app.sidebar.get_allocated_width()
                result['terminal_x'] = app.terminal.translate_coordinates(app, 0, 0)[0]
                app.start_resize(app.divider, SimpleNamespace(button=1, x_root=100))
                event = SimpleNamespace(button=1, x_root=180)
                app.move_resize(app.divider, event)
                app.end_resize(app.divider, event)
                return False
            def collapse():
                result['width'] = app.sidebar.get_allocated_width()
                result['new_terminal_x'] = app.terminal.translate_coordinates(app, 0, 0)[0]
                result['saved'] = int(Path(os.environ['AGENT_GUI_WIDTH_FILE']).read_text())
                app.toggle_sidebar()
                result['collapsed'] = app.rail.get_visible() and not app.sidebar.get_visible()
                app.toggle_sidebar()
                return False
            def finish():
                result['restored'] = app.sidebar.get_visible() and not app.rail.get_visible()
                result['pane_count'] = len(tmux('list-panes', '-t', 'projects').splitlines())
                app.close()
                return False
            GLib.timeout_add(1000, drag)
            GLib.timeout_add(1300, collapse)
            GLib.timeout_add(1600, finish)
            Gtk.main()
            self.assertEqual(result['initial'], 340)
            self.assertEqual(result['width'], 420)
            self.assertGreaterEqual(result['new_terminal_x'] - result['terminal_x'], 75)
            self.assertEqual(result['saved'], 420)
            self.assertTrue(result['collapsed'] and result['restored'])
            self.assertEqual(result['pane_count'], 1)
            self.assertEqual(native.Window.load_sidebar_width(), 420)

    def test_row_highlights_under_real_pointer(self):
        subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True)
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'cat')
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'],
                                               capture_output=True))
        tmux('split-window', '-h', '-b', '-l', '30', '-t', 'projects:',
             'sleep 20 # render sidebar test')
        tmux('select-pane', '-R', '-t', 'projects:')
        app = native.Window()
        app.move(100, 50)
        x11 = ctypes.CDLL('libX11.so.6')
        xtest = ctypes.CDLL('libXtst.so.6')
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        xtest.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                              ctypes.c_int, ctypes.c_ulong]
        display = x11.XOpenDisplay(None)
        self.assertTrue(display)
        self.addCleanup(x11.XCloseDisplay, display)
        result = {}

        def enter():
            row = app.rows.get_children()[1]
            result['row'] = row
            x, y = row.translate_coordinates(app, 30, 10)
            ax, ay = app.get_position()
            xtest.XTestFakeMotionEvent(display, -1, ax + x, ay + y, 0)
            x11.XFlush(display)
            return False

        def leave():
            result['hover'] = result['row'].get_style_context().has_class('hover')
            xtest.XTestFakeMotionEvent(display, -1, 1500, 900, 0)
            x11.XFlush(display)
            return False

        def finish():
            result['left'] = not result['row'].get_style_context().has_class('hover')
            app.close()
            return False

        GLib.timeout_add(1000, enter)
        GLib.timeout_add(1300, leave)
        GLib.timeout_add(1600, finish)
        Gtk.main()
        self.assertTrue(result['hover'])
        self.assertTrue(result['left'])

    def test_toolbar_history_new_tab_and_hover(self):
        subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True)
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'cat')
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'],
                                               capture_output=True))
        hook = Path(__file__).resolve().parents[1] / 'ack-notification.py'
        tmux('set-hook', '-g', 'session-window-changed',
             f"""run-shell "{shlex.quote(str(hook))} '#{{session_id}}' '#{{window_id}}' '#{{socket_path}}'" """.strip())
        tmux('set-option', '-t', 'projects', '@agent_recent_windows', '["@0"]')
        tmux('new-window', '-d', '-t', 'projects:', '-n', 'Second', 'cat')
        tmux('split-window', '-h', '-b', '-l', '30', '-t', 'projects:0',
             'sleep 20 # render sidebar test')
        tmux('select-pane', '-R', '-t', 'projects:0')
        tmux('split-window', '-h', '-b', '-l', '30', '-t', 'projects:1',
             'sleep 20 # render sidebar test')
        tmux('select-pane', '-R', '-t', 'projects:1')
        tmux('bind-key', '-n', 'C-F3', 'new-window', '-n', 'Created', 'cat')
        app = native.Window()
        result = {}

        def start():
            result['toolbar_visible'] = app.new_button.get_visible()
            row = app.rows.get_children()[1]
            event = Gdk.Event.new(Gdk.EventType.ENTER_NOTIFY)
            row.emit('enter-notify-event', event)
            result['hover'] = row.get_style_context().has_class('hover')
            row.emit('leave-notify-event', Gdk.Event.new(Gdk.EventType.LEAVE_NOTIFY))
            result['unhover'] = not row.get_style_context().has_class('hover')
            app.select_window({'id': '@1'})
            return False

        def go_back():
            result['back_enabled'] = app.back_button.get_sensitive()
            event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            event.keyval = Gdk.KEY_Left
            event.state = Gdk.ModifierType.MOD1_MASK
            result['back_handled'] = app.emit('key-press-event', event)
            return False

        def go_forward():
            result['after_back'] = tmux('display-message', '-p', '-t', 'projects:', '#{window_id}').strip()
            result['forward_enabled'] = app.forward_button.get_sensitive()
            event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            event.keyval = Gdk.KEY_Right
            event.state = Gdk.ModifierType.MOD1_MASK
            result['forward_handled'] = app.emit('key-press-event', event)
            return False

        def create():
            result['after_forward'] = tmux('display-message', '-p', '-t', 'projects:', '#{window_id}').strip()
            app.new_button.clicked()
            return False

        def finish():
            result['count'] = len(tmux('list-windows', '-t', 'projects').splitlines())
            app.close()
            return False

        GLib.timeout_add(1000, start)
        GLib.timeout_add(1900, go_back)
        GLib.timeout_add(2800, go_forward)
        GLib.timeout_add(3700, create)
        GLib.timeout_add(4600, finish)
        Gtk.main()
        self.assertTrue(result['toolbar_visible'])
        self.assertTrue(result['back_handled'])
        self.assertTrue(result['forward_handled'])
        self.assertTrue(result['hover'])
        self.assertTrue(result['unhover'])
        self.assertTrue(result['back_enabled'])
        self.assertEqual(result['after_back'], '@0')
        self.assertTrue(result['forward_enabled'])
        self.assertEqual(result['after_forward'], '@1')
        self.assertEqual(result['count'], 3)

    def test_slow_tmux_hook_does_not_block_the_interface(self):
        subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True)
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'cat')
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'],
                                               capture_output=True))
        tmux('new-window', '-d', '-t', 'projects:', '-n', 'Second', 'cat')
        target = tmux('display-message', '-p', '-t', 'projects:1', '#{window_id}').strip()
        tmux('set-hook', '-g', 'after-select-window', 'run-shell "sleep 2"')
        app = native.Window()
        result = {}

        def select():
            result['start'] = time.monotonic()
            app.select_window({'id': target})
            return False

        def check():
            result['elapsed'] = time.monotonic() - result['start']
            result['active'] = tmux('display-message', '-p', '-t', 'projects:', '#{window_id}').strip()
            app.close()
            return False

        GLib.timeout_add(300, select)
        GLib.timeout_add(500, check)
        Gtk.main()
        self.assertLess(result['elapsed'], 1.0)
        self.assertEqual(result['active'], target)

    def test_multiple_file_uris_are_separate_pastes(self):
        paths = ['/tmp/one image.png', "/tmp/another's image.png"]
        uris = [Gio.File.new_for_path(path).get_uri() for path in paths]
        texts = native.file_drop_texts(uris + ['https://example.org/not-local'])
        self.assertEqual([shlex.split(value)[0] for value in texts], paths)
        self.assertTrue(all(value.endswith(' ') for value in texts))

    def test_file_paste_remains_bracketed_through_tmux(self):
        if os.environ.get('SLON_EXPECT_WAYLAND') == '1':
            self.assertIn('Wayland', type(Gdk.Display.get_default()).__name__)
        subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'],
                       capture_output=True)
        cache = Path.home() / '.cache/agent-terminal'
        with tempfile.TemporaryDirectory(prefix='native-paste-test-', dir=cache) as temporary:
            output = Path(temporary) / 'bytes'
            image = Path(temporary) / 'image with spaces.png'
            image.write_bytes(b'file')
            reader = ("import os,sys,tty; tty.setraw(0); os.write(1,b'\\x1b[?2004h'); "
                      "data=b''; "
                      "exec(\"while b'\\\\x1b[201~' not in data:\\n data += os.read(0,4096)\"); "
                      "open(sys.argv[1],'wb').write(data)")
            tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects',
                 '/usr/bin/python3', '-u', '-c', reader, str(output))
            self.addCleanup(lambda: subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'],
                                                   capture_output=True))
            app = native.Window()
            uri = Gio.File.new_for_path(str(image)).get_uri()
            GLib.timeout_add(1600, lambda: (app.terminal.paste_text(native.file_drop_texts([uri])[0]), False)[1])
            close_timer = GLib.timeout_add(2600, lambda: (app.close(), False)[1])
            Gtk.main()
            pending = GLib.MainContext.default().find_source_by_id(close_timer)
            if pending is not None:
                pending.destroy()
            self.assertTrue(output.exists(), 'tmux did not deliver a complete bracketed paste')
            payload = output.read_bytes()
            self.assertTrue(payload.startswith(b'\x1b[200~'), payload)
            self.assertTrue(payload.endswith(b'\x1b[201~'), payload)
            self.assertIn(str(image).encode(), payload)

    def test_sidebar_wheel_and_scroll_position(self):
        subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True)
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'cat')
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'],
                                               capture_output=True))
        tmux('split-window', '-h', '-b', '-l', '30', '-t', 'projects:',
             'sleep 30 # render sidebar test')
        tmux('select-pane', '-R', '-t', 'projects:')
        app = native.Window()
        app.move(100, 50)
        app.resize(900, 400)
        x11 = ctypes.CDLL('libX11.so.6')
        xtest = ctypes.CDLL('libXtst.so.6')
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        xtest.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                              ctypes.c_int, ctypes.c_ulong]
        xtest.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        display = x11.XOpenDisplay(None)
        self.assertTrue(display)
        self.addCleanup(x11.XCloseDisplay, display)
        results = {}

        def populate():
            GLib.source_remove(app.refresh_timer)
            app.refresh_timer = None
            state = copy.deepcopy(app.state)
            item = state['groups'][0]['windows'][0]
            state['groups'][0]['windows'] = [dict(item, id=f'@{i}', title=f'Вкладка {i}', active=i == 0)
                                              for i in range(60)]
            results['state'] = state
            app.apply_state(state)
            return False

        def scroll():
            x, y = app.get_position()
            xtest.XTestFakeMotionEvent(display, -1, x + 120, y + 130, 0)
            for _ in range(5):
                xtest.XTestFakeButtonEvent(display, 5, 1, 0)
                xtest.XTestFakeButtonEvent(display, 5, 0, 0)
            x11.XFlush(display)
            return False

        def switch():
            results['before'] = app.scroller.get_vadjustment().get_value()
            state = copy.deepcopy(results['state'])
            state['groups'][0]['windows'][0]['active'] = False
            state['groups'][0]['windows'][1]['active'] = True
            app.apply_state(state)
            return False

        def finish():
            results['after'] = app.scroller.get_vadjustment().get_value()
            app.close()
            return False

        GLib.timeout_add(1500, populate)
        GLib.timeout_add(2100, scroll)
        GLib.timeout_add(2500, switch)
        GLib.timeout_add(3200, finish)
        Gtk.main()
        self.assertGreater(results['before'], 0)
        self.assertAlmostEqual(results['after'], results['before'], delta=1)

    def test_keyboard_switch_and_search_follow_active_row(self):
        subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True)
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'cat')
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True))
        app = native.Window()
        app.cycle_sidebar_window = lambda *_args: None
        app.resize(900, 400)
        result = {}
        def populate():
            GLib.source_remove(app.refresh_timer)
            app.refresh_timer = None
            # This test supplies synthetic state directly, including during
            # the short burst of keyboard-driven refreshes.
            app.refresh = lambda: True
            state = copy.deepcopy(app.state)
            item = state['groups'][0]['windows'][0]
            state['groups'][0]['windows'] = [dict(item, id=f'@{i}', title=f'Вкладка {i}', active=i == 0) for i in range(60)]
            result['state'] = state
            app.apply_state(state)
            return False
        def switch_keyboard():
            state = copy.deepcopy(result['state'])
            state['groups'][0]['windows'][0]['active'] = False
            state['groups'][0]['windows'][50]['active'] = True
            app.followed_window = '@50'
            app.on_key(app, SimpleNamespace(state=Gdk.ModifierType.CONTROL_MASK, keyval=Gdk.KEY_Tab, hardware_keycode=23))
            app.apply_state(state)
            result['state'] = state
            return False
        def switch_preview():
            result['keyboard_scroll'] = app.scroller.get_vadjustment().get_value()
            state = copy.deepcopy(result['state'])
            state['groups'][0]['windows'][50]['active'] = False
            state['groups'][0]['windows'][2]['active'] = True
            app.keyboard_follow_until = 0
            app.popup_open = True
            app.apply_state(state)
            result['state'] = state
            return False
        def switch_project():
            result['preview_scroll'] = app.scroller.get_vadjustment().get_value()
            app.popup_open = False
            app.keyboard_follow_until = 0
            app.on_key(app, SimpleNamespace(state=Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK,
                                             keyval=Gdk.KEY_5, hardware_keycode=14))
            state = copy.deepcopy(result['state'])
            state['groups'][0]['windows'][2]['active'] = False
            state['groups'][0]['windows'][48]['active'] = True
            second_group = copy.deepcopy(state['groups'][0])
            second_group['name'] = 'Второй проект'
            second_group['windows'] = state['groups'][0]['windows'][30:]
            state['groups'][0]['windows'] = state['groups'][0]['windows'][:30]
            state['groups'].append(second_group)
            app.apply_state(state)
            result['state'] = state
            return False
        def switch_numbered_tab():
            result['project_scroll'] = app.scroller.get_vadjustment().get_value()
            app.keyboard_follow_until = 0
            app.on_key(app, SimpleNamespace(state=Gdk.ModifierType.MOD1_MASK,
                                             keyval=Gdk.KEY_3, hardware_keycode=12))
            state = copy.deepcopy(result['state'])
            state['groups'][1]['windows'][18]['active'] = False
            state['groups'][0]['windows'][3]['active'] = True
            app.apply_state(state)
            return False
        def finish():
            result['tab_scroll'] = app.scroller.get_vadjustment().get_value()
            app.close()
            return False
        GLib.timeout_add(1000, populate)
        GLib.timeout_add(1500, switch_keyboard)
        GLib.timeout_add(2100, switch_preview)
        GLib.timeout_add(2700, switch_project)
        GLib.timeout_add(3300, switch_numbered_tab)
        GLib.timeout_add(3900, finish)
        Gtk.main()
        self.assertGreater(result['keyboard_scroll'], 500)
        self.assertLess(result['preview_scroll'], result['keyboard_scroll'])
        self.assertGreater(result['project_scroll'], 500)
        self.assertLess(result['tab_scroll'], result['project_scroll'])

    def test_ctrl_tab_scrolls_to_new_row_below_viewport(self):
        subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True)
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'cat')
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True))
        app = native.Window()
        app.cycle_sidebar_window = lambda *_args: None
        app.resize(900, 400)
        result = {}
        def populate():
            GLib.source_remove(app.refresh_timer)
            app.refresh_timer = None
            app.refresh = lambda: True
            state = copy.deepcopy(app.state)
            item = state['groups'][0]['windows'][0]
            items = [dict(item, id=f'@{i}', title=f'Вкладка {i}: Подробное название задачи для проверки переноса строки', active=i == 25) for i in range(60)]
            other_group = copy.deepcopy(state['groups'][0])
            other_group['name'] = 'Другой проект'
            state['groups'][0]['windows'] = items[:26]
            other_group['windows'] = items[26:]
            state['groups'].append(other_group)
            result['state'] = state
            app.apply_state(state)
            return False
        def position():
            adj = app.scroller.get_vadjustment()
            row = app.active_row
            top = row.translate_coordinates(app.rows, 0, 0)[1]
            adj.set_value(top + row.get_allocated_height() - adj.get_page_size())
            result['before'] = adj.get_value()
            return False
        def switch():
            app.on_key(app, SimpleNamespace(state=Gdk.ModifierType.CONTROL_MASK, keyval=Gdk.KEY_Tab, hardware_keycode=23))
            state = copy.deepcopy(result['state'])
            state['groups'][0]['windows'][25]['active'] = False
            state['groups'][1]['windows'][0]['active'] = True
            # Exercise the case where an idle callback runs before the next
            # GTK layout, as can happen during a burst of state updates.
            idle_add = GLib.idle_add
            def early_idle(callback, *args, **kwargs):
                if callback.__name__ == 'restore_scroll':
                    callback(*args)
                    return 0
                return idle_add(callback, *args, **kwargs)
            with mock.patch.object(GLib, 'idle_add', side_effect=early_idle):
                app.apply_state(state)
                state = copy.deepcopy(state)
                state['groups'][1]['windows'][0]['active'] = False
                state['groups'][1]['windows'][1]['active'] = True
                app.apply_state(state)
            return False
        def finish():
            adj = app.scroller.get_vadjustment()
            result['after'] = adj.get_value()
            result['top'] = app.active_row.translate_coordinates(app.rows, 0, 0)[1]
            result['bottom'] = result['top'] + app.active_row.get_allocated_height()
            result['page'] = adj.get_page_size()
            app.close()
            return False
        GLib.timeout_add(1000, populate)
        GLib.timeout_add(1500, position)
        GLib.timeout_add(1800, switch)
        GLib.timeout_add(2300, finish)
        Gtk.main()
        self.assertGreater(result['after'], result['before'])
        self.assertGreaterEqual(result['top'], result['after'] - 1)
        self.assertLessEqual(result['bottom'], result['after'] + result['page'] + 1)

    def test_click_targets_pressed_tab_during_sidebar_refresh(self):
        subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True)
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'cat')
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True))
        state = native.model.parse_state('', '')
        item = {'attention': False, 'sleeping': False, 'tag': ''}
        state['groups'] = [{'name': 'Проект', 'path': '', 'depth': 0,
                            'collapsed': False, 'tag': '', 'windows': [
                                dict(item, id=f'@{i}', title=f'Вкладка {i}', active=i == 0)
                                for i in range(3)]}]
        state['sidebar_hidden'] = False
        snapshot = mock.patch.object(native.model, 'snapshot', return_value=state)
        snapshot.start()
        self.addCleanup(snapshot.stop)
        app = native.Window()
        app.resize(900, 600)
        selected = []
        app.select_window = lambda item, **_kwargs: selected.append(item['id'])
        result = {}
        def setup():
            GLib.source_remove(app.refresh_timer)
            app.refresh_timer = None
            app.refresh = lambda: True
            result['state'] = state
            app.apply_state(state)
            return False
        def press_and_refresh():
            row = app.rows.get_children()[2]
            item = result['state']['groups'][0]['windows'][1]
            event = SimpleNamespace(button=1, x=10, y=10)
            group = result['state']['groups'][0]
            other = app.rows.get_children()[3]
            app.on_window_press(row, event, item, group)
            app.on_window_release(other, event, group['windows'][2])
            app.on_window_press(row, event, item, group)
            app.on_window_release(row, SimpleNamespace(button=1, x=-10, y=10), item)
            result['cancelled'] = list(selected)
            app.on_window_press(row, event, item, group)
            state = copy.deepcopy(result['state'])
            state['groups'][0]['windows'].insert(0, dict(state['groups'][0]['windows'][0], id='@new', active=False))
            app.apply_state(state)
            result['same_row'] = app.rows.get_children()[2] is row
            app.on_window_release(row, event, item)
            result['count'] = len(app.rows.get_children())
            app.close()
            return False
        GLib.timeout_add(700, setup)
        GLib.timeout_add(1100, press_and_refresh)
        Gtk.main()
        self.assertTrue(result['same_row'])
        self.assertEqual(result['cancelled'], [])
        self.assertEqual(selected, ['@1'])
        self.assertEqual(result['count'], 5)

    def test_mobile_takeover_and_mouse_reclaim(self):
        subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True)
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'cat')
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'],
                                               capture_output=True))
        tmux('split-window', '-h', '-b', '-l', '30', '-t', 'projects:',
             'sleep 30 # render sidebar test')
        tmux('select-pane', '-R', '-t', 'projects:')
        app = native.Window()
        app.move(100, 50)
        app.resize(1000, 650)
        x11 = ctypes.CDLL('libX11.so.6')
        xtest = ctypes.CDLL('libXtst.so.6')
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        xtest.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                              ctypes.c_int, ctypes.c_ulong]
        xtest.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        display = x11.XOpenDisplay(None)
        self.assertTrue(display)
        self.addCleanup(x11.XCloseDisplay, display)
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 80, 0, 0))
        results = {}
        processes = []

        def start_phone():
            env = dict(os.environ, TERM='xterm-256color')
            env.pop('TMUX', None)
            process = subprocess.Popen(['/usr/bin/python3', str(Path(__file__).resolve().parents[2] /
                                        'server/slon.py'), 'terminal', 'test-mobile-device-123456'],
                                       stdin=slave, stdout=slave, stderr=slave, env=env, start_new_session=True)
            processes.append(process)
            return False

        def click_to_reclaim():
            results['phone_device'] = tmux('show-options', '-qv', '-t', 'projects', '@slon_device').strip()
            results['phone_sidebar'] = app.sidebar.get_visible()
            x, y = app.get_position()
            xtest.XTestFakeMotionEvent(display, -1, x + 800, y + 200, 0)
            xtest.XTestFakeButtonEvent(display, 1, 1, 0)
            xtest.XTestFakeButtonEvent(display, 1, 0, 0)
            x11.XFlush(display)
            return False

        def finish():
            results['desktop_device'] = tmux('show-options', '-qv', '-t', 'projects', '@slon_device').strip()
            results['desktop_sidebar'] = app.sidebar.get_visible()
            app.close()
            return False

        GLib.timeout_add(1500, start_phone)
        GLib.timeout_add(3000, click_to_reclaim)
        GLib.timeout_add(5100, finish)
        try:
            Gtk.main()
            self.assertEqual(results['phone_device'], 'mobile')
            self.assertFalse(results['phone_sidebar'])
            self.assertEqual(results['desktop_device'], 'desktop')
            self.assertTrue(results['desktop_sidebar'])
        finally:
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=2)

    def test_search_and_close_popups_restore_sidebar(self):
        subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'], capture_output=True)
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'cat')
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'],
                                               capture_output=True))
        tmux('split-window', '-h', '-b', '-l', '30', '-t', 'projects:',
             'sleep 30 # render sidebar test')
        tmux('select-pane', '-R', '-t', 'projects:')
        app = native.Window()
        results = {}

        def check_search():
            results['search_preview'] = tmux('show-options', '-qv', '-t', 'projects', '@agent_preview').strip()
            results['search_hidden'] = app.sidebar.get_visible()
            app.terminal.feed_child(b'\x1b')
            return False

        def open_close():
            results['search_finished'] = not app.popup_open
            results['search_restored'] = app.sidebar.get_visible()
            app.open_popup('close')
            return False

        def cancel_close():
            results['close_hidden'] = app.popup_open and app.sidebar.get_visible()
            app.terminal.feed_child(b'\x1b')
            return False

        def finish():
            results['close_finished'] = not app.popup_open
            results['close_restored'] = app.sidebar.get_visible()
            app.close()
            return False

        GLib.timeout_add(1500, lambda: (app.open_popup('search'), False)[1])
        GLib.timeout_add(2500, check_search)
        GLib.timeout_add(3700, open_close)
        GLib.timeout_add(4700, cancel_close)
        GLib.timeout_add(5900, finish)
        Gtk.main()
        self.assertEqual(results['search_preview'], '1')
        self.assertTrue(results['search_hidden'])
        self.assertTrue(results['search_finished'])
        self.assertTrue(results['search_restored'])
        self.assertTrue(results['close_hidden'])
        self.assertTrue(results['close_finished'])
        self.assertTrue(results['close_restored'])

    def test_render_select_and_drop_file(self):
        subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'],
                       capture_output=True)
        tmux('-f', '/dev/null', 'new-session', '-d', '-s', 'projects', 'cat')
        self.addCleanup(lambda: subprocess.run(['tmux', '-L', 'slon-native-gui-test', 'kill-server'],
                                               capture_output=True))
        tmux('split-window', '-h', '-b', '-l', '30', '-t', 'projects:',
             'sleep 30 # render sidebar test')
        tmux('select-pane', '-R', '-t', 'projects:')
        tmux('new-window', '-d', '-t', 'projects:', '-n', 'Second', 'cat')
        tmux('split-window', '-h', '-b', '-l', '30', '-t', 'projects:1',
             'sleep 30 # render sidebar test')
        tmux('select-pane', '-R', '-t', 'projects:1')
        tmux('select-window', '-t', 'projects:0')
        tmux('bind-key', '-n', 'C-F1', 'next-window')
        tmux('bind-key', '-n', 'C-F2', 'previous-window')
        app = native.Window()
        app.move(350, 50)
        app.resize(1000, 650)
        source = Gtk.Window()
        source.set_default_size(200, 120)
        source.move(30, 50)
        label = Gtk.EventBox()
        label.add(Gtk.Label(label='Drag file'))
        label.drag_source_set(Gdk.ModifierType.BUTTON1_MASK,
                              [Gtk.TargetEntry.new('text/uri-list', 0, 0)],
                              Gdk.DragAction.COPY)
        source.add(label)
        cache = Path.home() / '.cache/agent-terminal'
        with tempfile.TemporaryDirectory(prefix='native-dnd-test-', dir=cache) as temporary:
            old_state = os.environ.get('TABBY_STATE_DIR')
            os.environ['AGENT_GUI_WIDTH_FILE'] = str(Path(temporary) / 'sidebar-width')
            self.addCleanup(os.environ.pop, 'AGENT_GUI_WIDTH_FILE', None)
            os.environ['TABBY_STATE_DIR'] = temporary
            def restore_state():
                if old_state is None:
                    os.environ.pop('TABBY_STATE_DIR', None)
                else:
                    os.environ['TABBY_STATE_DIR'] = old_state
            self.addCleanup(restore_state)
            path = Path(temporary) / 'file with spaces.txt'
            path.write_text('test')
            label.connect('drag-data-get', lambda _w, _ctx, selection, _info, _time:
                          selection.set_uris([Gio.File.new_for_path(str(path)).get_uri()]))
            source.show_all()
            x11 = ctypes.CDLL('libX11.so.6')
            xtest = ctypes.CDLL('libXtst.so.6')
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XFlush.argtypes = [ctypes.c_void_p]
            x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
            xtest.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                                  ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
            xtest.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                                  ctypes.c_int, ctypes.c_ulong]
            xtest.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                               ctypes.c_int, ctypes.c_ulong]
            x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            x11.XKeysymToKeycode.restype = ctypes.c_ubyte
            display = x11.XOpenDisplay(None)
            self.assertTrue(display)
            self.addCleanup(x11.XCloseDisplay, display)
            results = {}
            old_directory, old_prefix = native.SOCKET_DIR, native.RUNTIME_PREFIX
            native.SOCKET_DIR, native.RUNTIME_PREFIX = Path(temporary), 'test-'
            self.addCleanup(lambda: setattr(native, 'SOCKET_DIR', old_directory))
            self.addCleanup(lambda: setattr(native, 'RUNTIME_PREFIX', old_prefix))
            sid = tmux('display-message', '-p', '-t', 'projects', '#{session_id}').strip()
            listener = socket.socket(socket.AF_UNIX)
            listener.bind(str(Path(temporary) / ('test-tabby-daemon-' + sid + '.sock')))
            listener.listen(1)
            self.addCleanup(listener.close)

            def read_reorder():
                connection, _ = listener.accept()
                with connection:
                    results['reorder'] = json.loads(connection.recv(4096))
            threading.Thread(target=read_reorder, daemon=True).start()

            def motion(x, y):
                xtest.XTestFakeMotionEvent(display, -1, x, y, 0)
                x11.XFlush(display)

            def press(value):
                xtest.XTestFakeButtonEvent(display, 1, value, 0)
                x11.XFlush(display)

            def keyboard_forward():
                ctrl = x11.XKeysymToKeycode(display, Gdk.KEY_Control_L)
                tab = x11.XKeysymToKeycode(display, Gdk.KEY_Tab)
                for key, down in [(ctrl, 1), (tab, 1), (tab, 0), (ctrl, 0)]:
                    xtest.XTestFakeKeyEvent(display, key, down, 0)
                x11.XFlush(display)
                return False

            def check_keyboard():
                results['after_key'] = tmux('display-message', '-p', '-t', 'projects:', '#{window_index}').strip()
                return False

            def keyboard_backward():
                ctrl = x11.XKeysymToKeycode(display, Gdk.KEY_Control_L)
                shift = x11.XKeysymToKeycode(display, Gdk.KEY_Shift_L)
                tab = x11.XKeysymToKeycode(display, Gdk.KEY_Tab)
                for key, down in [(ctrl, 1), (shift, 1), (tab, 1), (tab, 0), (shift, 0), (ctrl, 0)]:
                    xtest.XTestFakeKeyEvent(display, key, down, 0)
                x11.XFlush(display)
                return False

            def check_ready():
                results['visible'] = app.sidebar.get_visible()
                results['groups'] = len(app.state['groups']) if app.state else 0
                first, second = app.rows.get_children()[1:3]
                x1, y1 = first.translate_coordinates(app, 15, 10)
                x2, y2 = second.translate_coordinates(app, 15, 10)
                ax, ay = app.get_position()
                results['first'] = (ax + x1, ay + y1)
                results['second'] = (ax + x2, ay + y2)
                motion(*results['first'])
                return False

            def set_tags():
                app.set_tag('blue', {'id': '@0'}, None)
                app.set_tag('red', None, {'path': temporary})
                results['chat_tag'] = tmux('show-options', '-wqv', '-t', '@0', '@slon_chat_tag').strip()
                results['project_tags'] = json.loads((Path(temporary) / 'project-tags.json').read_text())
                return False

            def capture():
                results['active'] = tmux('display-message', '-p', '-t', 'projects:', '#{window_index}').strip()
                results['screen'] = tmux('capture-pane', '-p', '-t', '%2')
                source.destroy()
                app.close()
                return False

            def begin_resize():
                x, y = app.divider.translate_coordinates(app, 3, 100)
                ax, ay = app.get_position()
                results['divider'] = (ax + x, ay + y)
                motion(*results['divider'])
                return False

            GLib.timeout_add(1100, set_tags)
            GLib.timeout_add(1500, check_ready)
            GLib.timeout_add(1600, lambda: (press(1), False)[1])
            GLib.timeout_add(1700, lambda: (motion(results['first'][0] + 10, results['first'][1]), False)[1])
            GLib.timeout_add(1800, lambda: (motion(*results['second']), False)[1])
            GLib.timeout_add(1900, lambda: (press(0), False)[1])
            GLib.timeout_add(2100, lambda: (results.update(after_drag=tmux('display-message', '-p', '-t', 'projects:', '#{window_index}').strip()), False)[1])
            GLib.timeout_add(2200, lambda: (motion(*results['second']), False)[1])
            GLib.timeout_add(2300, lambda: (press(1), False)[1])
            GLib.timeout_add(2400, lambda: (press(0), False)[1])
            GLib.timeout_add(2700, keyboard_forward)
            GLib.timeout_add(2950, check_keyboard)
            GLib.timeout_add(3100, keyboard_backward)
            GLib.timeout_add(3350, begin_resize)
            GLib.timeout_add(3450, lambda: (press(1), False)[1])
            GLib.timeout_add(3550, lambda: (motion(results['divider'][0] + 30, results['divider'][1]), False)[1])
            GLib.timeout_add(3650, lambda: (press(0), False)[1])
            GLib.timeout_add(4100, lambda: (motion(100, 100), False)[1])
            GLib.timeout_add(4200, lambda: (press(1), False)[1])
            GLib.timeout_add(4300, lambda: (motion(180, 110), False)[1])
            GLib.timeout_add(4400, lambda: (motion(500, 130), False)[1])
            GLib.timeout_add(4500, lambda: (motion(1150, 160), False)[1])
            GLib.timeout_add(4700, lambda: (press(0), False)[1])
            GLib.timeout_add(5400, capture)
            Gtk.main()
            self.assertTrue(results['visible'])
            self.assertEqual(results['groups'], 1)
            self.assertEqual(results['chat_tag'], 'blue')
            self.assertEqual(results['project_tags'][temporary], 'red')
            self.assertEqual(results['reorder']['payload']['resolved_action'], 'reorder_window')
            self.assertEqual(results['reorder']['payload']['resolved_target'], '@0\x1f@1')
            self.assertEqual(results['after_drag'], '0')
            self.assertEqual(results['after_key'], '0')
            self.assertEqual(results['active'], '1')
            self.assertIn(str(path), results['screen'].replace('\n', ''))
            self.assertEqual(len(tmux('list-windows', '-t', 'projects').splitlines()), 2)


if __name__ == '__main__':
    unittest.main()
