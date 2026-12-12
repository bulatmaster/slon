#!/usr/bin/env python3
"""Local JSON-lines/PTY adapter. No sockets or shell command interpolation."""
import base64
import fcntl
import json
import os
from pathlib import Path
import pty
import selectors
import signal
import struct
import sys
import termios


def main():
    token, width, height = sys.argv[1:]
    pid, master = pty.fork()
    if pid == 0:
        os.environ.pop('SSH_ORIGINAL_COMMAND', None)
        os.environ.pop('TMUX', None)
        os.environ.pop('TMUX_PANE', None)
        os.environ['TERM'] = 'xterm-256color'
        os.execv(sys.executable, [sys.executable, str(Path(__file__).with_name('slon.py')),
                                 'local-terminal', token])
    def resize(w, h):
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack('HHHH', max(1, min(1000, h)), max(1, min(1000, w)), 0, 0))
    resize(int(width), int(height))
    selector = selectors.DefaultSelector()
    selector.register(master, selectors.EVENT_READ)
    selector.register(0, selectors.EVENT_READ)
    pending = b''
    try:
        while True:
            for key, _ in selector.select():
                if key.fd == master:
                    try:
                        data = os.read(master, 65536)
                    except OSError:
                        return
                    if not data:
                        return
                    print(json.dumps({'output': base64.b64encode(data).decode()}), flush=True)
                else:
                    data = os.read(0, 65536)
                    if not data:
                        return
                    pending += data
                    while b'\n' in pending:
                        line, pending = pending.split(b'\n', 1)
                        message = json.loads(line)
                        if 'input' in message:
                            data = base64.b64decode(message['input'], validate=True)
                            while data:
                                data = data[os.write(master, data):]
                        elif 'resize' in message:
                            resize(*message['resize'])
    finally:
        selector.close()
        os.close(master)
        try:
            os.kill(pid, signal.SIGHUP)
        except ProcessLookupError:
            pass
        os.waitpid(pid, 0)


if __name__ == '__main__':
    main()
