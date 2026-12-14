#!/usr/bin/env python3
"""Synthetic mouse-aware program that copies its own selection via OSC 52."""
import base64
import os
import re
import sys
import termios
import time
import tty

fd = sys.stdin.fileno()
saved = termios.tcgetattr(fd)
try:
    tty.setraw(fd)
    os.write(1, b'\x1b[?1002h\x1b[?1006h\x1b[2J\x1b[H\x1b[3;1H> SLON_COPY_ABC')
    received = b''
    while True:
        received += os.read(fd, 256)
        if re.search(rb'\x1b\[<32;\d+;\d+M', received) and re.search(rb'\x1b\[<0;\d+;\d+m', received):
            os.write(1, b'\x1b]52;c;' + base64.b64encode(b'SLON_COPY_ABC') + b'\x07')
            time.sleep(20)
            break
finally:
    os.write(1, b'\x1b[?1002l\x1b[?1006l')
    termios.tcsetattr(fd, termios.TCSADRAIN, saved)
