"""Exercise SLON notifications with real tmux and a private D-Bus service."""
import base64
import json
import os
from pathlib import Path
import pty
import subprocess
import sys
import tempfile
import threading
import time

import gi
gi.require_version('Gio', '2.0')
from gi.repository import Gio, GLib

REPO = Path(__file__).resolve().parents[2]
XML = '''<node><interface name="org.freedesktop.Notifications">
<method name="Notify"><arg type="s" direction="in"/><arg type="u" direction="in"/>
<arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="s" direction="in"/>
<arg type="as" direction="in"/><arg type="a{sv}" direction="in"/><arg type="i" direction="in"/>
<arg type="u" direction="out"/></method>
<method name="GetServerInformation"><arg type="s" direction="out"/><arg type="s" direction="out"/>
<arg type="s" direction="out"/><arg type="s" direction="out"/></method>
<method name="GetCapabilities"><arg type="as" direction="out"/></method></interface></node>'''


def wait_for(predicate, description, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(.05)
    raise RuntimeError('Timed out: ' + description)


events = []
connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
interface = Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0]
def call(_connection, _sender, _path, _interface, method, parameters, invocation):
    if method == 'Notify':
        app, previous, _icon, summary, *_ = parameters.unpack()
        events.append((app, previous, summary))
        invocation.return_value(GLib.Variant('(u)', (42,)))
    elif method == 'GetServerInformation':
        invocation.return_value(GLib.Variant('(ssss)', ('SLON test', 'SLON', '1', '1.2')))
    elif method == 'GetCapabilities':
        invocation.return_value(GLib.Variant('(as)', ([],)))
connection.register_object('/org/freedesktop/Notifications', interface, call, None, None)
Gio.bus_own_name_on_connection(connection, 'org.freedesktop.Notifications', Gio.BusNameOwnerFlags.NONE, None, None)
loop = GLib.MainLoop()
thread = threading.Thread(target=loop.run, daemon=True)
thread.start()
wait_for(lambda: connection.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus',
    'org.freedesktop.DBus', 'NameHasOwner', GLib.Variant('(s)', ('org.freedesktop.Notifications',)),
    GLib.VariantType.new('(b)'), Gio.DBusCallFlags.NONE, 1000, None).unpack()[0], 'notification service')
with tempfile.TemporaryDirectory(prefix='slon-notifications-') as directory:
    root = Path(directory)
    env = {**os.environ, 'HOME': str(root), 'TMUX_TMPDIR': str(root), 'TERM': 'xterm-256color',
           'SLON_SOCKET': 'agent-terminal', 'SLON_SESSION': 'projects'}
    env.pop('TMUX', None)
    def tmux(*args):
        return subprocess.check_output(['tmux', '-L', 'agent-terminal', *args], env=env, text=True).strip()
    terminal = None
    master = slave = None
    try:
        subprocess.run(['tmux', '-L', 'agent-terminal', '-f', '/dev/null', 'new-session', '-d',
                        '-s', 'projects', '-n', 'chat', 'bash --noprofile --norc'], env=env, check=True)
        pane = tmux('display-message', '-p', '-t', 'projects', '#{pane_id}')
        window = tmux('display-message', '-p', '-t', 'projects', '#{window_id}')
        session = tmux('display-message', '-p', '-t', 'projects', '#{session_id}')
        socket_path = tmux('display-message', '-p', '-t', 'projects', '#{socket_path}')
        notify_env = {**env, 'TMUX': socket_path + ',0,0', 'TMUX_PANE': pane}
        hook = REPO / ('desktop/notify.py' if os.environ.get('SLON_TEST_LEGACY') == '1' else 'server/notify.py')
        def send(turn):
            payload = json.dumps({'type': 'agent-turn-complete', 'turn-id': turn})
            result = subprocess.run([sys.executable, str(hook), 'codex', payload],
                                    env=notify_env, check=True, timeout=10, capture_output=True)
            if result.stderr:
                raise RuntimeError('Notification hook failed: ' + result.stderr.decode(errors='replace'))
        send('synthetic-1')
        wait_for(lambda: len(events) == 1, 'first notification')
        if events[0][0] != 'SLON' or not events[0][2].startswith('🔔 '):
            raise RuntimeError('Notification content is incorrect')
        send('synthetic-1')
        if len(events) != 1:
            raise RuntimeError('Duplicate notification was not suppressed')
        send('synthetic-2')
        wait_for(lambda: len(events) == 2, 'replacement notification')
        if events[1][1] != 42:
            raise RuntimeError('Notification was not replaced')
        request = base64.urlsafe_b64encode(json.dumps({'action': 'list'}).encode()).decode()
        result = subprocess.check_output([sys.executable, str(REPO / 'server/slon.py'), 'api', request], env=env)
        rows = json.loads(result)['result']['windows']
        if not any(row['id'] == window and row['bell'] for row in rows):
            raise RuntimeError('SLON API did not expose the unread badge')
        master, slave = pty.openpty()
        terminal = subprocess.Popen(['tmux', '-L', 'agent-terminal', 'attach-session', '-t', 'projects'],
                                    env=env, stdin=slave, stdout=slave, stderr=slave)
        wait_for(lambda: tmux('display-message', '-p', '-t', 'projects', '#{session_attached}') != '0', 'tmux attach')
        subprocess.run([sys.executable, str(REPO / 'server/ack-notification.py'), session, window, socket_path],
                       env=env, check=True, timeout=10)
        wait_for(lambda: tmux('show-option', '-w', '-t', window, '-qv', '@agent_attention') == '',
                 'unread badge acknowledgement', timeout=8)
        print('D-Bus notification, deduplication, SLON badge and acknowledgement passed.')
    finally:
        if terminal is not None and terminal.poll() is None:
            terminal.terminate()
            terminal.wait(timeout=5)
        if master is not None:
            os.close(master)
        if slave is not None:
            os.close(slave)
        subprocess.run(['tmux', '-L', 'agent-terminal', 'kill-server'], env=env, capture_output=True)
loop.quit()
thread.join(timeout=5)
